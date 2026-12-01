import secrets
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods, require_POST

from community.models import (
    ChannelRolePermission,
    ChannelMessage,
    GamingServer,
    MessageReaction,
    ModerationAction,
    ModerationReport,
    ServerAuditLog,
    ServerChannel,
    ServerInvite,
    ServerMembership,
    ServerRole,
)
from community.forms import (
    ChannelMessageForm,
    ServerChannelForm,
    ServerCreateForm,
    ServerEditForm,
    ServerInviteForm,
    ModerationReportForm,
    MemberRoleForm,
    ServerRoleForm,
)

MESSAGE_REACTION_CHOICES = ("👍", "❤️", "😂", "🎮", "🔥")


def _get_membership(user, server):
    """Return membership or None."""
    if not user.is_authenticated:
        return None
    return ServerMembership.objects.filter(
        server=server, user=user, is_banned=False,
    ).select_related("role").first()


def _require_membership(user, server):
    m = _get_membership(user, server)
    if not m:
        raise PermissionDenied
    return m


def _can_moderate(membership):
    if not membership:
        return False
    r = membership.role
    return bool(
        r and (r.can_moderate or r.can_manage_members)
        and not _is_timed_out(membership)
    )


def _is_timed_out(membership):
    return bool(membership and membership.timeout_until and membership.timeout_until > timezone.now())


def _log_server_action(server, actor, action, target=None, **details):
    ServerAuditLog.objects.create(
        server=server,
        actor=actor,
        action=action,
        target_type=target.__class__.__name__ if target is not None else "",
        target_id=target.pk if target is not None else None,
        details=details,
    )


def _channel_permission(channel, membership):
    if not membership or not membership.role_id:
        return None
    return ChannelRolePermission.objects.filter(
        channel=channel, role_id=membership.role_id,
    ).first()


def _can_access_channel(user, channel):
    membership = None
    if user.is_authenticated:
        membership = ServerMembership.objects.filter(
            server=channel.server, user=user,
        ).select_related("role").first()
        if membership and membership.is_banned:
            return False
        if channel.server.owner_id == user.pk:
            return True
    if membership:
        permission = _channel_permission(channel, membership)
        return permission.can_view if permission else True
    return channel.server.is_public and not channel.is_private


def _can_send_to_channel(user, channel, membership):
    if not membership or membership.is_banned or _is_timed_out(membership):
        return False
    permission = _channel_permission(channel, membership)
    if permission:
        return permission.can_send_messages
    return not membership.role or membership.role.can_send_messages


def _can_manage_channels(user, server):
    if user.is_authenticated and server.owner_id == user.pk:
        return True
    membership = _get_membership(user, server)
    return bool(membership and membership.role and membership.role.can_manage_channels)


def _can_manage_members(user, server):
    if user.is_authenticated and server.owner_id == user.pk:
        return True
    membership = _get_membership(user, server)
    return bool(membership and membership.role and membership.role.can_manage_members)


def _owner_role_id(server):
    return ServerMembership.objects.filter(
        server=server, user_id=server.owner_id,
    ).values_list("role_id", flat=True).first()


def _actor_role_rank(user, server):
    if server.owner_id == user.pk:
        owner_role = server.roles.filter(pk=_owner_role_id(server)).first()
        return owner_role.position if owner_role else 100
    membership = _get_membership(user, server)
    return membership.role.position if membership and membership.role else -1


def _can_manage_role(user, server, role):
    if not _can_manage_members(user, server):
        return False
    if role.pk == _owner_role_id(server):
        return False
    if server.owner_id == user.pk:
        return True
    return bool(
        not role.is_default
        and role.position < _actor_role_rank(user, server)
    )


# ─── Server Discovery ─────────────────────────────────────────────────────────

def server_discover(request):
    servers = GamingServer.objects.filter(is_public=True).order_by("-created_at")
    if request.user.is_authenticated:
        memberships = ServerMembership.objects.filter(
            server_id=OuterRef("pk"),
            user=request.user,
        )
        servers = servers.annotate(
            is_member=Exists(memberships.filter(is_banned=False)),
            is_banned=Exists(memberships.filter(is_banned=True)),
        )
    search = request.GET.get("q", "").strip()
    if search:
        servers = servers.filter(name__icontains=search)
    category = request.GET.get("category", "").strip()
    if category in GamingServer.Category.values:
        servers = servers.filter(category=category)
    page = Paginator(servers, 12).get_page(request.GET.get("page"))
    return render(request, "community/discover.html", {
        "servers": page,
        "search": search,
        "selected_category": category,
        "categories": GamingServer.Category.choices,
    })


@login_required
def my_servers(request):
    memberships = ServerMembership.objects.filter(
        user=request.user,
        is_banned=False,
    ).select_related("server", "role").order_by("server__name")
    return render(request, "community/my_servers.html", {
        "memberships": memberships,
    })


def channel_discover(request):
    channels = ServerChannel.objects.filter(
        server__is_public=True,
        is_private=False,
        is_nsfw=False,
    ).select_related("server").order_by("server__name", "position", "name")
    if request.user.is_authenticated:
        memberships = ServerMembership.objects.filter(
            server_id=OuterRef("server_id"),
            user=request.user,
        )
        channels = channels.annotate(
            server_is_member=Exists(memberships.filter(is_banned=False)),
            server_is_banned=Exists(memberships.filter(is_banned=True)),
        )
    search = request.GET.get("q", "").strip()
    if search:
        channels = channels.filter(
            Q(name__icontains=search)
            | Q(topic__icontains=search)
            | Q(server__name__icontains=search)
        )
    page = Paginator(channels, 18).get_page(request.GET.get("page"))
    return render(request, "community/channel_discover.html", {
        "channels": page,
        "search": search,
    })


@login_required
def server_create(request):
    form = ServerCreateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            server = form.save(commit=False)
            server.owner = request.user
            if not server.slug:
                server.slug = slugify(server.name)[:110]
            server.save()
            # Create default roles
            owner_role = ServerRole.objects.create(
                server=server, name="Owner", color="#f59e0b",
                can_manage_channels=True, can_manage_members=True,
                can_moderate=True, position=100,
            )
            ServerRole.objects.create(
                server=server, name="Admin", color="#a782ff",
                can_manage_channels=True, can_manage_members=True,
                can_moderate=True, position=90,
            )
            ServerRole.objects.create(
                server=server, name="Moderator", color="#7192ff",
                can_moderate=True, position=80,
            )
            member_role = ServerRole.objects.create(
                server=server, name="Member", color="#6b7280",
                is_default=True, position=0,
            )
            # Add owner as member
            ServerMembership.objects.create(
                server=server, user=request.user, role=owner_role,
            )
            # Create a default general channel
            ServerChannel.objects.create(
                server=server, name="general", kind=ServerChannel.Kind.TEXT,
                topic="General discussion", position=0,
            )
            _log_server_action(server, request.user, "server.created", server)
        messages.success(request, f"Server '{server.name}' created.")
        return redirect("community:server", slug=server.slug)
    return render(request, "community/server_create.html", {"form": form})


@login_required
def server_edit(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if server.owner_id != request.user.pk:
        raise PermissionDenied
    form = ServerEditForm(request.POST or None, request.FILES or None, instance=server)
    if request.method == "POST" and form.is_valid():
        server = form.save()
        _log_server_action(server, request.user, "server.updated", server)
        messages.success(request, "Server settings updated.")
        return redirect("community:server", slug=server.slug)
    return render(request, "community/server_edit.html", {
        "form": form,
        "server": server,
    })


@login_required
def server_roles(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    memberships = server.memberships.select_related("user", "role").filter(
        is_banned=False,
    )
    actor_rank = _actor_role_rank(request.user, server)
    owner_role_id = _owner_role_id(server)
    roles = []
    assignable_roles = []
    for role in server.roles.all():
        editable = _can_manage_role(request.user, server, role)
        roles.append({
            "role": role,
            "editable": editable,
            "can_delete": editable and not role.is_default and not role.members.exists(),
            "member_count": role.members.count(),
        })
        if role.pk != owner_role_id and role.position < actor_rank:
            assignable_roles.append(role)
    return render(request, "community/role_management.html", {
        "server": server,
        "roles": roles,
        "memberships": memberships,
        "assignable_roles": assignable_roles,
    })


@login_required
def role_create(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    rank = _actor_role_rank(request.user, server)
    form = ServerRoleForm(request.POST or None, actor_rank=rank)
    if request.method == "POST" and form.is_valid():
        role = form.save(commit=False)
        role.server = server
        role.save()
        _log_server_action(server, request.user, "role.created", role)
        messages.success(request, f"Role '{role.name}' created.")
        return redirect("community:server_roles", slug=server.slug)
    return render(request, "community/role_form.html", {
        "form": form, "server": server, "heading": "Create role",
    })


@login_required
def role_edit(request, slug, role_id):
    server = get_object_or_404(GamingServer, slug=slug)
    role = get_object_or_404(ServerRole, pk=role_id, server=server)
    if not _can_manage_role(request.user, server, role):
        raise PermissionDenied
    form = ServerRoleForm(
        request.POST or None,
        instance=role,
        actor_rank=_actor_role_rank(request.user, server),
    )
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        _log_server_action(server, request.user, "role.updated", updated)
        messages.success(request, f"Role '{updated.name}' updated.")
        return redirect("community:server_roles", slug=server.slug)
    return render(request, "community/role_form.html", {
        "form": form, "server": server, "role": role, "heading": "Edit role",
    })


@login_required
@require_POST
def role_delete(request, slug, role_id):
    server = get_object_or_404(GamingServer, slug=slug)
    role = get_object_or_404(ServerRole, pk=role_id, server=server)
    if not _can_manage_role(request.user, server, role):
        raise PermissionDenied
    if role.is_default or role.members.exists():
        messages.error(request, "Reassign members before deleting this role.")
        return redirect("community:server_roles", slug=server.slug)
    role_id, role_name = role.pk, role.name
    with transaction.atomic():
        _log_server_action(
            server, request.user, "role.deleted", role, name=role_name,
        )
        role.delete()
    messages.success(request, f"Role '{role_name}' deleted.")
    return redirect("community:server_roles", slug=server.slug)


@login_required
@require_POST
def role_assign(request, slug, user_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    target = get_object_or_404(
        ServerMembership.objects.select_related("role"),
        server=server,
        user_id=user_id,
        is_banned=False,
    )
    actor_rank = _actor_role_rank(request.user, server)
    if target.user_id == server.owner_id or (
        target.user_id == request.user.pk
        or (
            server.owner_id != request.user.pk
            and target.role
            and target.role.position >= actor_rank
        )
    ):
        raise PermissionDenied
    form = MemberRoleForm(request.POST, roles=server.roles.all())
    if not form.is_valid():
        messages.error(request, "Choose a valid role.")
        return redirect("community:server_roles", slug=server.slug)
    role = form.cleaned_data["role"]
    if role is None:
        role = server.roles.filter(is_default=True).first()
    if (
        role is not None
        and (
            role.pk == _owner_role_id(server)
            or role.position >= actor_rank
        )
    ):
        raise PermissionDenied
    previous_role_id = target.role_id
    target.role = role
    target.save(update_fields=("role", "updated_at"))
    if previous_role_id != target.role_id:
        _log_server_action(
            server, request.user, "member.role_assigned", target,
            role_id=target.role_id,
        )
    messages.success(request, f"Role updated for {target.user.username}.")
    return redirect("community:server_roles", slug=server.slug)


@login_required
def channel_create(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_channels(request.user, server):
        raise PermissionDenied
    form = ServerChannelForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        channel = form.save(commit=False)
        channel.server = server
        channel.save()
        _log_server_action(server, request.user, "channel.created", channel)
        messages.success(request, f"#{channel.name} created.")
        return redirect("community:channel", slug=server.slug, channel_id=channel.pk)
    return render(request, "community/channel_form.html", {
        "form": form,
        "server": server,
        "creating": True,
    })


@login_required
def channel_edit(request, slug, channel_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_channels(request.user, server):
        raise PermissionDenied
    channel = get_object_or_404(ServerChannel, pk=channel_id, server=server)
    form = ServerChannelForm(request.POST or None, instance=channel)
    if request.method == "POST" and form.is_valid():
        channel = form.save()
        _log_server_action(server, request.user, "channel.updated", channel)
        messages.success(request, f"#{channel.name} updated.")
        return redirect("community:channel", slug=server.slug, channel_id=channel.pk)
    return render(request, "community/channel_form.html", {
        "form": form,
        "server": server,
        "channel": channel,
        "creating": False,
    })


@login_required
@require_POST
def channel_delete(request, slug, channel_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_channels(request.user, server):
        raise PermissionDenied
    channel = get_object_or_404(ServerChannel, pk=channel_id, server=server)
    _log_server_action(server, request.user, "channel.deleted", channel, name=channel.name)
    channel.delete()
    messages.success(request, "Channel deleted.")
    return redirect("community:server", slug=server.slug)


@login_required
def server_invites(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    return render(request, "community/server_invites.html", {
        "server": server,
        "invites": server.invites.order_by("-created_at"),
        "form": ServerInviteForm(),
    })


@login_required
@require_POST
def server_invite_create(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    form = ServerInviteForm(request.POST)
    if not form.is_valid():
        return render(request, "community/server_invites.html", {
            "server": server,
            "invites": server.invites.order_by("-created_at"),
            "form": form,
        })
    invite = ServerInvite.objects.create(
        server=server,
        created_by=request.user,
        code=secrets.token_urlsafe(9)[:12],
        max_uses=form.cleaned_data.get("max_uses") or 0,
        expires_at=form.cleaned_data.get("expires_at"),
    )
    _log_server_action(server, request.user, "invite.created", invite, code=invite.code)
    messages.success(request, "Invite created.")
    return redirect("community:server_invites", slug=server.slug)


@login_required
@require_POST
def server_invite_revoke(request, slug, invite_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_members(request.user, server):
        raise PermissionDenied
    invite = get_object_or_404(ServerInvite, pk=invite_id, server=server)
    _log_server_action(server, request.user, "invite.revoked", invite, code=invite.code)
    invite.delete()
    messages.success(request, "Invite revoked.")
    return redirect("community:server_invites", slug=server.slug)


def server_home(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    membership_record = (
        ServerMembership.objects.filter(server=server, user=request.user).first()
        if request.user.is_authenticated
        else None
    )
    membership = (
        membership_record
        if membership_record and not membership_record.is_banned
        else None
    )
    is_banned = bool(membership_record and membership_record.is_banned)

    if is_banned:
        return render(request, "community/server_private.html", {
            "server": server,
            "is_banned": True,
        })
    if not server.is_public and not membership:
        return render(request, "community/server_private.html", {
            "server": server,
            "is_banned": False,
        })

    channels = server.channels.all()
    first_text = channels.filter(kind=ServerChannel.Kind.TEXT).first()
    return redirect("community:channel", slug=slug, channel_id=first_text.pk) \
        if first_text else render(request, "community/server_home.html", {
            "server": server,
            "membership": membership,
            "is_banned": is_banned,
            "channels": channels,
            "can_manage_channels": _can_manage_channels(request.user, server),
            "can_manage_members": _can_manage_members(request.user, server),
        })


def channel_view(request, slug, channel_id):
    server = get_object_or_404(GamingServer, slug=slug)
    channel = get_object_or_404(ServerChannel, pk=channel_id, server=server)
    membership = _get_membership(request.user, server)

    if not _can_access_channel(request.user, channel):
        raise PermissionDenied

    msgs = (
        ChannelMessage.objects
        .filter(channel=channel, is_deleted=False)
        .select_related("author__profile")
        .prefetch_related("reactions")
    )
    page = Paginator(msgs, 50).get_page(request.GET.get("page", "last"))
    message_ids = [message.pk for message in page.object_list]
    reaction_counts = {}
    if message_ids:
        for row in MessageReaction.objects.filter(
            message_id__in=message_ids,
        ).values("message_id", "emoji").annotate(count=Count("pk")):
            reaction_counts.setdefault(row["message_id"], {})[row["emoji"]] = row["count"]
    user_reactions = {}
    if request.user.is_authenticated and message_ids:
        for message_id, emoji in MessageReaction.objects.filter(
            message_id__in=message_ids,
            user=request.user,
        ).order_by("-created_at").values_list("message_id", "emoji"):
            user_reactions.setdefault(message_id, emoji)
    for message in page.object_list:
        counts = reaction_counts.get(message.pk, {})
        emojis = list(MESSAGE_REACTION_CHOICES)
        emojis.extend(sorted(set(counts) - set(emojis)))
        message.reaction_options = [
            {
                "emoji": emoji,
                "count": counts.get(emoji, 0),
                "selected": user_reactions.get(message.pk) == emoji,
            }
            for emoji in emojis
        ]

    if request.method == "POST":
        if not _can_send_to_channel(request.user, channel, membership):
            raise PermissionDenied
        body = request.POST.get("body", "").strip()
        if body and len(body) <= 2000:
            if channel.slowmode_seconds:
                last_message = ChannelMessage.objects.filter(
                    channel=channel, author=request.user, is_deleted=False,
                ).order_by("-created_at").first()
                if last_message and (
                    last_message.created_at
                    + timedelta(seconds=channel.slowmode_seconds)
                    > timezone.now()
                ):
                    messages.warning(request, "Slowmode is active for this channel.")
                    return redirect("community:channel", slug=slug, channel_id=channel_id)
            msg = ChannelMessage.objects.create(
                channel=channel,
                author=request.user,
                body=body,
            )
            # Broadcast via Channels
            from asgiref.sync import async_to_sync
            from channels.layers import get_channel_layer
            layer = get_channel_layer()
            if layer:
                async_to_sync(layer.group_send)(
                    f"channel_{channel.pk}",
                    {
                        "type": "chat.message",
                        "message_id": msg.pk,
                        "author": request.user.username,
                        "body": body,
                        "created_at": msg.created_at.isoformat(),
                    },
                )
            return redirect("community:channel", slug=slug, channel_id=channel_id)

    members = (
        ServerMembership.objects
        .filter(server=server, is_banned=False)
        .select_related("user__profile", "role")
        .order_by("user__username")
    )
    return render(request, "community/channel.html", {
        "server": server,
        "channel": channel,
        "membership": membership,
        "is_banned": bool(
            request.user.is_authenticated
            and ServerMembership.objects.filter(
                server=server,
                user=request.user,
                is_banned=True,
            ).exists()
        ),
        "channels": server.channels.all(),
        "messages_page": page,
        "members": members,
        "can_moderate": _can_moderate(membership),
        "can_send_messages": bool(
            _can_send_to_channel(request.user, channel, membership)
        ),
        "can_react_messages": bool(membership),
        "can_manage_channel_permissions": _can_manage_channels(request.user, server),
        "can_manage_channels": _can_manage_channels(request.user, server),
        "can_manage_members": _can_manage_members(request.user, server),
    })


@login_required
@require_POST
def join_server(request, slug):
    with transaction.atomic():
        server = get_object_or_404(
            GamingServer.objects.select_for_update(),
            slug=slug,
        )
        if not server.is_public:
            messages.error(request, "Private servers require a valid invite.")
            return redirect("community:server", slug=slug)
        existing = ServerMembership.objects.filter(
            server=server,
            user=request.user,
        ).first()
        if existing:
            if existing.is_banned:
                messages.error(request, "You are banned from this server.")
            else:
                messages.info(request, "You are already a member.")
            return redirect("community:server", slug=slug)
        default_role = ServerRole.objects.filter(server=server, is_default=True).first()
        membership, created = ServerMembership.objects.get_or_create(
            server=server,
            user=request.user,
            defaults={"role": default_role},
        )
        if not created:
            if membership.is_banned:
                messages.error(request, "You are banned from this server.")
            else:
                messages.info(request, "You are already a member.")
            return redirect("community:server", slug=slug)
        _log_server_action(server, request.user, "member.joined", request.user)
        messages.success(request, f"You joined {server.name}.")
    return redirect("community:server", slug=slug)


@login_required
@require_POST
def leave_server(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if server.owner == request.user:
        messages.error(request, "Transfer ownership before leaving your server.")
        return redirect("community:server", slug=slug)
    ServerMembership.objects.filter(server=server, user=request.user).delete()
    _log_server_action(server, request.user, "member.left", request.user)
    messages.info(request, f"You left {server.name}.")
    return redirect("community:discover")


@require_http_methods(["GET", "POST"])
def join_by_invite(request, code):
    invite = get_object_or_404(ServerInvite, code=code)
    if not invite.is_valid:
        messages.error(request, "This invite link has expired or reached its use limit.")
        return redirect("community:discover")
    server = invite.server
    if request.method == "GET":
        if request.user.is_authenticated:
            existing = ServerMembership.objects.filter(server=server, user=request.user).first()
            if existing and existing.is_banned:
                messages.error(request, "You are banned from this server.")
                return redirect("community:discover")
            if existing:
                return redirect("community:server", slug=server.slug)
        return render(request, "community/invite_landing.html", {
            "server": server, "invite": invite,
        })

    if not request.user.is_authenticated:
        messages.info(request, "Sign in to accept this invite.")
        return redirect(f"user:login?next={request.path}")

    with transaction.atomic():
        invite = get_object_or_404(
            ServerInvite.objects.select_for_update().select_related("server"),
            code=code,
        )
        if not invite.is_valid:
            messages.error(request, "This invite link has expired or reached its use limit.")
            return redirect("community:discover")
        server = invite.server
        existing = ServerMembership.objects.filter(server=server, user=request.user).first()
        if existing and existing.is_banned:
            messages.error(request, "You are banned from this server.")
            return redirect("community:discover")
        if existing:
            messages.info(request, "You are already a member.")
            return redirect("community:server", slug=server.slug)
        default_role = ServerRole.objects.filter(server=server, is_default=True).first()
        ServerMembership.objects.create(
            server=server, user=request.user, role=default_role,
        )
        invite.uses += 1
        invite.save(update_fields=("uses",))
        _log_server_action(server, request.user, "member.joined_by_invite", request.user)
    messages.success(request, f"You joined {server.name}.")
    return redirect("community:server", slug=server.slug)


@login_required
@require_POST
def delete_message(request, message_id):
    msg = get_object_or_404(ChannelMessage, pk=message_id)
    membership = _get_membership(request.user, msg.channel.server)
    if not _can_access_channel(request.user, msg.channel):
        raise PermissionDenied
    if msg.author != request.user and not _can_moderate(membership):
        raise PermissionDenied
    msg.is_deleted = True
    msg.body = "[deleted]"
    msg.save(update_fields=("is_deleted", "body", "updated_at"))
    _log_server_action(
        msg.channel.server, request.user, "message.deleted", msg,
        moderator=msg.author_id != request.user.pk,
    )
    return redirect(
        "community:channel",
        slug=msg.channel.server.slug,
        channel_id=msg.channel_id,
    )


@login_required
@require_POST
def react_message(request, message_id):
    msg = get_object_or_404(
        ChannelMessage.objects.select_related("channel__server"),
        pk=message_id,
        is_deleted=False,
    )
    membership = _get_membership(request.user, msg.channel.server)
    if not membership or not _can_access_channel(request.user, msg.channel):
        raise PermissionDenied
    emoji = request.POST.get("emoji", "").strip()[:12]
    if not emoji:
        return redirect(
            "community:channel",
            slug=msg.channel.server.slug,
            channel_id=msg.channel_id,
        )
    with transaction.atomic():
        ChannelMessage.objects.select_for_update().get(pk=msg.pk)
        reactions = MessageReaction.objects.filter(message=msg, user=request.user)
        if reactions.filter(emoji=emoji).exists():
            reactions.delete()
        else:
            reactions.exclude(emoji=emoji).delete()
            MessageReaction.objects.get_or_create(
                message=msg,
                user=request.user,
                emoji=emoji,
            )
    return redirect(
        "community:channel",
        slug=msg.channel.server.slug,
        channel_id=msg.channel_id,
    )


@login_required
@require_POST
def report_message(request, message_id):
    message = get_object_or_404(
        ChannelMessage.objects.select_related("channel__server"),
        pk=message_id,
        is_deleted=False,
    )
    server = message.channel.server
    if not _can_access_channel(request.user, message.channel):
        raise PermissionDenied
    if message.author_id == request.user.pk:
        raise PermissionDenied
    form = ModerationReportForm(request.POST)
    if form.is_valid():
        report = form.save(commit=False)
        report.server = server
        report.reporter = request.user
        report.message = message
        report.save()
        _log_server_action(server, request.user, "report.created", report)
        messages.success(request, "Your report was sent to the moderators.")
    else:
        messages.error(request, "Choose a report reason and try again.")
    return redirect(
        "community:channel", slug=server.slug, channel_id=message.channel_id,
    )


def _can_review_reports(user, server):
    if user.is_authenticated and server.owner_id == user.pk:
        return True
    return _can_moderate(_get_membership(user, server))


@login_required
def moderation_queue(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_review_reports(request.user, server):
        raise PermissionDenied
    reports = server.reports.select_related(
        "reporter", "message__author", "message__channel", "reviewed_by",
    )
    return render(request, "community/moderation_queue.html", {
        "server": server,
        "reports": reports,
        "statuses": ModerationReport.Status.choices,
    })


@login_required
@require_POST
def update_report(request, slug, report_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_review_reports(request.user, server):
        raise PermissionDenied
    report = get_object_or_404(ModerationReport, pk=report_id, server=server)
    status = request.POST.get("status", "")
    if status not in ModerationReport.Status.values:
        messages.error(request, "Select a valid report status.")
        return redirect("community:moderation_queue", slug=slug)
    report.status = status
    report.reviewed_by = request.user
    report.reviewer_note = request.POST.get("reviewer_note", "").strip()[:500]
    report.save(update_fields=("status", "reviewed_by", "reviewer_note", "updated_at"))
    _log_server_action(server, request.user, "report.reviewed", report, status=status)
    return redirect("community:moderation_queue", slug=slug)


@login_required
@require_POST
def moderate_member(request, slug, user_id):
    server = get_object_or_404(GamingServer, slug=slug)
    actor_membership = _get_membership(request.user, server)
    if not _can_review_reports(request.user, server):
        raise PermissionDenied
    target = get_object_or_404(ServerMembership, server=server, user_id=user_id)
    if target.user_id == server.owner_id or target.user_id == request.user.pk:
        raise PermissionDenied
    if server.owner_id != request.user.pk:
        actor_rank = actor_membership.role.position if actor_membership and actor_membership.role else 0
        target_rank = target.role.position if target.role else 0
        if target_rank >= actor_rank:
            raise PermissionDenied

    kind = request.POST.get("action", "")
    reason = request.POST.get("reason", "").strip()[:200]
    expires_at = None
    if kind == ModerationAction.Kind.BAN:
        target.is_banned = True
        target.ban_reason = reason
        target.timeout_until = None
        target.timeout_reason = ""
        target.save(update_fields=("is_banned", "ban_reason", "timeout_until", "timeout_reason", "updated_at"))
    elif kind == ModerationAction.Kind.UNBAN:
        target.is_banned = False
        target.ban_reason = ""
        target.save(update_fields=("is_banned", "ban_reason", "updated_at"))
    elif kind == ModerationAction.Kind.TIMEOUT:
        try:
            minutes = int(request.POST.get("minutes", ""))
        except (TypeError, ValueError):
            minutes = 0
        if not 1 <= minutes <= 10080:
            messages.error(request, "Timeout duration must be between 1 minute and 7 days.")
            return redirect("community:moderation_queue", slug=slug)
        expires_at = timezone.now() + timedelta(minutes=minutes)
        target.timeout_until = expires_at
        target.timeout_reason = reason
        target.save(update_fields=("timeout_until", "timeout_reason", "updated_at"))
    else:
        messages.error(request, "Select a valid moderation action.")
        return redirect("community:moderation_queue", slug=slug)

    ModerationAction.objects.create(
        server=server,
        actor=request.user,
        target=target.user,
        kind=kind,
        reason=reason,
        expires_at=expires_at,
    )
    _log_server_action(server, request.user, "member.moderated", target, kind=kind)
    messages.success(request, f"Moderation action applied to {target.user.username}.")
    return redirect("community:moderation_queue", slug=slug)


@login_required
def server_audit_log(request, slug):
    server = get_object_or_404(GamingServer, slug=slug)
    membership = _get_membership(request.user, server)
    if not (
        server.owner_id == request.user.pk
        or (membership and membership.role and membership.role.can_view_audit_log)
    ):
        raise PermissionDenied
    entries = server.audit_logs.select_related("actor")
    return render(request, "community/audit_log.html", {
        "server": server,
        "entries": Paginator(entries, 50).get_page(request.GET.get("page")),
    })


@login_required
@require_http_methods(["GET", "POST"])
def channel_permissions(request, slug, channel_id):
    server = get_object_or_404(GamingServer, slug=slug)
    if not _can_manage_channels(request.user, server):
        raise PermissionDenied
    actor_membership = _get_membership(request.user, server)
    actor_rank = actor_membership.role.position if actor_membership and actor_membership.role else 9999
    channel = get_object_or_404(ServerChannel, pk=channel_id, server=server)
    roles = server.roles.all()
    editable_roles = [
        role for role in roles
        if request.user.pk == server.owner_id or (
            actor_membership and actor_membership.role and role.position < actor_rank
        )
    ]
    if request.method == "POST":
        for role in editable_roles:
            if request.POST.get(f"override_{role.pk}") == "on":
                ChannelRolePermission.objects.update_or_create(
                    channel=channel,
                    role=role,
                    defaults={
                        "can_view": request.POST.get(f"view_{role.pk}") == "on",
                        "can_send_messages": request.POST.get(f"send_{role.pk}") == "on",
                    },
                )
            else:
                ChannelRolePermission.objects.filter(channel=channel, role=role).delete()
        _log_server_action(server, request.user, "channel.permissions_updated", channel)
        messages.success(request, "Channel role permissions updated.")
        return redirect(
            "community:channel_permissions", slug=slug, channel_id=channel.pk,
        )
    permissions = {
        item.role_id: item
        for item in ChannelRolePermission.objects.filter(channel=channel)
    }
    return render(request, "community/channel_permissions.html", {
        "server": server,
        "channel": channel,
        "role_rows": [
            {"role": role, "permission": permissions.get(role.pk)}
            for role in editable_roles
        ],
    })
