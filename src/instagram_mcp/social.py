"""Interactions for connected Instagram accounts."""

import asyncio
from typing import TYPE_CHECKING, ClassVar, Literal, override

from pydantic import Field

from instagram_mcp.delivery import expose
from instagram_mcp.publish import local
from instagram_mcp.tools import Identifier, Page, Tool

if TYPE_CHECKING:
    from instagram_mcp.graph import Data, Graph


class Comments(Page):
    """List comments and nested replies under a publication."""

    scope: ClassVar[str] = "manage_comments"
    media_id: Identifier

    @override
    async def execute(self, graph: Graph) -> Data:
        """Get comments on owned media."""
        return await self.page(
            graph,
            f"{self.media_id}/comments",
            "id,text,from,timestamp,hidden,replies{id,text,from,timestamp,parent_id}",
        )


class Comment(Tool):
    """A comment on owned media."""

    scope: ClassVar[str] = "manage_comments"
    comment_id: Identifier


class Reply(Comment):
    """Reply publicly to an existing comment."""

    message: str = Field(min_length=1)

    @override
    async def execute(self, graph: Graph) -> Data:
        """Send once."""
        return await graph.request(f"{self.comment_id}/replies", {"message": self.message}, "POST")


class Hide(Comment):
    """Hide a comment or restore it with hide=false."""

    hide: bool

    @override
    async def execute(self, graph: Graph) -> Data:
        """Set comment visibility."""
        return await graph.request(self.comment_id, {"hide": self.hide}, "POST")


class Delete(Comment):
    """Permanently delete a comment from owned media."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Remove one comment."""
        return await graph.request(self.comment_id, method="DELETE")


class Enable(Tool):
    """Enable or disable commenting on an owned publication."""

    scope: ClassVar[str] = "manage_comments"
    media_id: Identifier
    enabled: bool

    @override
    async def execute(self, graph: Graph) -> Data:
        """Set commenting policy."""
        return await graph.request(self.media_id, {"comment_enabled": self.enabled}, "POST")


SOCIAL: dict[str, type[Tool]] = {
    "list_comments": Comments,
    "reply_to_comment": Reply,
    "hide_comment": Hide,
    "delete_comment": Delete,
    "set_comments_enabled": Enable,
}


class Conversations(Page):
    """List current Instagram Direct conversations."""

    scope: ClassVar[str] = "manage_messages"

    @override
    async def execute(self, graph: Graph) -> Data:
        """Include participant IDs for replies."""
        return await self.page(
            graph,
            f"{graph.profile_path}/conversations",
            "id,updated_time,participants",
            platform="instagram",
        )


class Messages(Page):
    """Read a Direct thread. Meta limits message details to the latest 20."""

    scope: ClassVar[str] = "manage_messages"
    conversation_id: str = Field(pattern=r"^[a-zA-Z0-9_:=+-]+$")

    @override
    async def execute(self, graph: Graph) -> Data:
        """Request one page of messages."""
        return await self.page(
            graph, f"{self.conversation_id}/messages", "id,created_time,from,to,message,attachments"
        )


SOCIAL.update(list_conversations=Conversations, list_messages=Messages)


class Direct(Tool):
    """A recipient in an existing Direct conversation."""

    scope: ClassVar[str] = "manage_messages"
    recipient_id: Identifier

    async def send(self, graph: Graph, **payload: object) -> Data:
        """Make exactly one send request."""
        return await graph.request(
            f"{graph.uid}/messages", {"recipient": {"id": self.recipient_id}, **payload}, "POST"
        )


class Text(Direct):
    """Reply to an eligible Instagram-scoped recipient ID with text."""

    text: str = Field(min_length=1)

    @override
    async def execute(self, graph: Graph) -> Data:
        """Send a Direct message."""
        return await self.send(graph, message={"text": self.text})


class Seen(Direct):
    """Mark incoming messages from a recipient as seen."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Acknowledge incoming messages."""
        return await self.send(graph, sender_action="mark_seen")


class Attachment(Direct):
    """Send a local file to an eligible recipient in Direct."""

    path: str
    kind: Literal["image", "audio", "video", "file"]

    @override
    async def execute(self, graph: Graph) -> Data:
        """Expose the attachment only during delivery."""
        path = await asyncio.to_thread(local, self.path)
        async with expose([path]) as urls:
            return await self.send(
                graph, message={"attachment": {"type": self.kind, "payload": {"url": urls[0]}}}
            )


SOCIAL.update(send_message=Text, mark_seen=Seen, send_attachment=Attachment)


class Replies(Page):
    """Continue reading replies to one comment with its nested cursor."""

    scope: ClassVar[str] = "manage_comments"
    comment_id: Identifier

    @override
    async def execute(self, graph: Graph) -> Data:
        """Fetch one page of replies."""
        return await self.page(
            graph, f"{self.comment_id}/replies", "id,text,from,timestamp,parent_id,hidden"
        )


SOCIAL["list_replies"] = Replies


class Contact(Tool):
    """Read an eligible Direct participant's profile using an Instagram-scoped ID."""

    scope: ClassVar[str] = "manage_messages"
    recipient_id: Identifier

    @override
    async def execute(self, graph: Graph) -> Data:
        """Request only profile fields permitted by the messaging API."""
        fields = (
            "name,username,profile_pic,follower_count,is_user_follow_business,"
            "is_business_follow_user,is_verified_user"
        )
        return await graph.request(self.recipient_id, {"fields": fields})


SOCIAL["get_contact_profile"] = Contact
