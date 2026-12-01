from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.utils.text import slugify

from streams.models import (
    CoStreamInvitation,
    CoStreamSource,
    CreatorChannel,
    LiveSession,
    StreamChatMessage,
    StreamReaction,
)
from streams.permissions import (
    can_manage_creator_channel,
    managed_creator_channels,
    require_channel_management,
)
from streams.forms import CreatorChannelForm, CreatorCollaboratorForm, LiveSessionForm
from streams.services import (
    NativeStreamingConfigurationError,
    NativeStreamingServiceError,
    native_ingest_url,
    co_stream_source_ingest_url,
    provision_native_stream,
    provision_co_stream_source,
    remove_native_path,
    remove_native_stream,
    native_stream_is_ready,
)
from user.models import User
from user.permissions import role_required


# ─── Live Discovery ───────────────────────────────────────────────────────────

def live_discover(request):
    live = LiveSession.objects.filter(
        status=LiveSession.Status.LIVE,
        creator__is_active=True,
    ).filter(
        Q(channel__isnull=True)
        | Q(channel__is_active=True, channel__user__is_active=True)
    ).select_related("creator__profile", "game", "channel")
    upcoming = LiveSession.objects.filter(
        status=LiveSession.Status.SCHEDULED,
        scheduled_at__gte=timezone.now(),
        creator__is_active=True,
    ).filter(
        Q(channel__isnull=True)
        | Q(channel__is_active=True, channel__user__is_active=True)
    ).select_related("creator__profile", "game", "channel").order_by("scheduled_at")[:12]
    search = request.GET.get("q", "").strip()
    if search:
        live = live.filter(title__icontains=search)
    category = request.GET.get("category", "").strip()
    if category:
        live = live.filter(category__icontains=category)
    return render(request, "streams/discover.html", {
        "live_streams": live,
        "upcoming": upcoming,
        "search": search,
        "selected_category": category,
    })


def stream_detail(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("creator__profile", "game"),
        pk=session_id,
    )
    if not session.creator.is_active or (
        session.channel_id
        and (
            not session.channel.is_active
            or not session.channel.user.is_active
        )
    ):
        raise Http404
    is_following = False
    if request.user.is_authenticated:
        from social.models import Follow
        is_following = Follow.objects.filter(
            follower=request.user, followee=session.creator,
        ).exists()
    is_creator = _can_manage_session(request.user, session)
    participant_source = None
    if request.user.is_authenticated:
        participant_source = CoStreamSource.objects.filter(
            invitation__session=session,
            invitation__invited_user=request.user,
            invitation__status=CoStreamInvitation.Status.ACCEPTED,
            status=CoStreamSource.Status.PROVISIONED,
        ).first()
    ingest_url = ""
    streaming_error = ""
    if (
        is_creator
        and session.native_path
        and session.status in {LiveSession.Status.STARTING, LiveSession.Status.LIVE}
    ):
        try:
            ingest_url = native_ingest_url(session)
        except NativeStreamingConfigurationError as exc:
            streaming_error = str(exc)
    reactions = session.reactions.values("emoji").annotate(
        count=Count("pk"),
    ).order_by("-count", "emoji")
    return render(request, "streams/stream_detail.html", {
        "session": session,
        "is_following": is_following,
        "embed": session.embed_html,
        "is_creator": is_creator,
        "ingest_url": ingest_url,
        "streaming_error": streaming_error,
        "chat_messages": session.chat_messages.select_related("author").order_by("-created_at")[:50],
        "reactions": reactions,
        "user_reactions": set(
            session.reactions.filter(user=request.user).values_list("emoji", flat=True)
        ) if request.user.is_authenticated else set(),
        "co_stream_invitations": session.co_stream_invitations.select_related("invited_user")
        if is_creator else (),
        "co_stream_sources": CoStreamSource.objects.filter(
            invitation__session=session,
        ).select_related("invitation__invited_user") if is_creator else (),
        "participant_source": participant_source,
        "user_invitation": session.co_stream_invitations.filter(
            invited_user=request.user, status=CoStreamInvitation.Status.PENDING,
        ).first() if request.user.is_authenticated else None,
        "ice_servers": getattr(settings, "PLAYTRACE_WEBRTC_ICE_SERVERS", []),
    })


# ─── Creator Channel ─────────────────────────────────────────────────────────

def creator_channel(request, slug):
    channel = get_object_or_404(
        CreatorChannel.objects.select_related("user__profile"),
        slug=slug,
        is_active=True,
        user__is_active=True,
    )
    sessions = LiveSession.objects.filter(
        channel=channel,
        creator__is_active=True,
    ).exclude(status=LiveSession.Status.CANCELLED).order_by("-created_at")[:10]
    from shorts.models import Short
    shorts = Short.objects.filter(
        creator=channel.user,
        is_published=True,
        processing_status=Short.ProcessingStatus.READY,
        moderation_status=Short.ModerationStatus.CLEAR,
    )[:8]

    is_following = False
    if request.user.is_authenticated:
        from social.models import Follow
        is_following = Follow.objects.filter(
            follower=request.user, followee=channel.user,
        ).exists()

    return render(request, "streams/creator_channel.html", {
        "channel": channel,
        "sessions": sessions,
        "shorts": shorts,
        "is_following": is_following,
        "follower_count": channel.follower_count,
    })


@role_required(User.Role.USER)
def my_channel(request):
    channels = managed_creator_channels(request.user)
    channel = None
    channel_id = request.GET.get("channel")
    if channel_id:
        channel = get_object_or_404(channels, pk=channel_id)
    else:
        channel = channels.filter(user=request.user).first() or channels.first()
    unavailable = CreatorChannel.objects.filter(
        user=request.user, is_active=False,
    ).exists() and channel is None
    dashboard = {}
    if channel:
        from shorts.models import Short

        sessions = channel.sessions.all()
        shorts = Short.objects.filter(creator=channel.user)
        dashboard = {
            "live_stream_count": sessions.filter(status=LiveSession.Status.LIVE).count(),
            "scheduled_stream_count": sessions.filter(
                status=LiveSession.Status.SCHEDULED,
            ).count(),
            "ended_stream_count": sessions.filter(status=LiveSession.Status.ENDED).count(),
            "draft_short_count": shorts.filter(is_published=False).count(),
            "published_short_count": shorts.filter(is_published=True).count(),
            "short_view_count": shorts.aggregate(total=Sum("view_count"))["total"] or 0,
        }
    return render(request, "streams/my_channel.html", {
        "channel": channel,
        "creator_channels": channels,
        "is_channel_owner": bool(channel and channel.user_id == request.user.pk),
        "channel_unavailable": unavailable,
        "dashboard": dashboard,
    })


@role_required(User.Role.USER)
def create_channel(request):
    if CreatorChannel.objects.filter(user=request.user).exists():
        return redirect("streams:my_channel")
    form = CreatorChannelForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        ch = form.save(commit=False)
        ch.user = request.user
        try:
            with transaction.atomic():
                ch.save()
        except IntegrityError:
            form.add_error(None, "A creator channel with these details already exists.")
            return render(request, "streams/create_channel.html", {"form": form})
        messages.success(request, "Creator channel created.")
        return redirect("streams:my_channel")
    return render(request, "streams/create_channel.html", {"form": form})


@role_required(User.Role.USER)
def edit_channel(request, channel_id):
    channel = get_object_or_404(
        CreatorChannel,
        pk=channel_id,
        user=request.user,
        is_active=True,
    )
    form = CreatorChannelForm(
        request.POST or None,
        request.FILES or None,
        instance=channel,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Creator channel updated.")
        return redirect(f"{reverse('streams:my_channel')}?channel={channel.pk}")
    return render(request, "streams/edit_channel.html", {
        "channel": channel,
        "form": form,
    })


@role_required(User.Role.USER)
def manage_collaborators(request, channel_id):
    channel = get_object_or_404(
        CreatorChannel,
        pk=channel_id,
        user=request.user,
        is_active=True,
    )
    form = CreatorCollaboratorForm(
        request.POST or None,
        channel=channel,
    )
    if request.method == "POST" and form.is_valid():
        channel.collaborators.add(form.cleaned_data["collaborator"])
        messages.success(request, "Collaborator added.")
        return redirect("streams:manage_collaborators", channel_id=channel.pk)
    return render(request, "streams/manage_collaborators.html", {
        "channel": channel,
        "collaborators": channel.collaborators.filter(
            role=User.Role.USER,
            is_active=True,
        ).order_by("username"),
        "form": form,
    })


@role_required(User.Role.USER)
@require_POST
def remove_collaborator(request, channel_id, user_id):
    channel = get_object_or_404(
        CreatorChannel,
        pk=channel_id,
        user=request.user,
        is_active=True,
    )
    collaborator = get_object_or_404(
        channel.collaborators,
        pk=user_id,
        role=User.Role.USER,
    )
    channel.collaborators.remove(collaborator)
    messages.success(request, "Collaborator removed.")
    return redirect("streams:manage_collaborators", channel_id=channel.pk)


@role_required(User.Role.USER)
def schedule_stream(request):
    channels = managed_creator_channels(request.user)
    if not channels.exists():
        if CreatorChannel.objects.filter(user=request.user).exists():
            raise PermissionDenied
        messages.error(request, "Create a creator channel first.")
        return redirect("streams:create_channel")
    initial_channel = channels.filter(pk=request.GET.get("channel")).first()
    form = LiveSessionForm(
        request.POST or None,
        request.FILES or None,
        channels=channels,
        initial={"channel": initial_channel} if initial_channel else None,
    )
    if request.method == "POST" and form.is_valid():
        session = form.save(commit=False)
        session.creator = request.user
        session.channel = form.cleaned_data["channel"] or channels.first()
        require_channel_management(request.user, session.channel)
        session.save()
        messages.success(request, "Stream scheduled.")
        return redirect(f"{reverse('streams:my_channel')}?channel={session.channel_id}")
    return render(request, "streams/schedule_stream.html", {"form": form})


def _can_manage_session(user, session):
    if not user.is_authenticated or not user.is_active:
        return False
    if session.channel_id:
        return can_manage_creator_channel(user, session.channel)
    return user.role == "USER" and session.creator_id == user.pk


def _provision_invitation_source(invitation):
    source, _ = CoStreamSource.objects.get_or_create(invitation=invitation)
    if source.path and source.status == CoStreamSource.Status.FAILED:
        try:
            remove_native_path(source.path)
        except (NativeStreamingConfigurationError, NativeStreamingServiceError) as exc:
            source.error_message = str(exc)[:300]
            source.save(update_fields=("error_message", "updated_at"))
            return source, str(exc)
    try:
        details = provision_co_stream_source(invitation)
    except (NativeStreamingConfigurationError, NativeStreamingServiceError) as exc:
        source.status = CoStreamSource.Status.FAILED
        source.error_message = str(exc)[:300]
        source.save(update_fields=("status", "error_message", "updated_at"))
        return source, str(exc)
    source.path = details["path"]
    source.publish_token = details["publish_token"]
    source.status = CoStreamSource.Status.PROVISIONED
    source.error_message = ""
    source.revoked_at = None
    source.save(update_fields=(
        "path",
        "publish_token",
        "status",
        "error_message",
        "revoked_at",
        "updated_at",
    ))
    return source, ""


def _provision_accepted_sources(session):
    failures = []
    invitations = CoStreamInvitation.objects.filter(
        session=session,
        status=CoStreamInvitation.Status.ACCEPTED,
    ).select_related("invited_user")
    for invitation in invitations:
        if not invitation.invited_user.is_active:
            continue
        existing = CoStreamSource.objects.filter(
            invitation=invitation,
            status=CoStreamSource.Status.PROVISIONED,
        ).exists()
        if not existing:
            _, error = _provision_invitation_source(invitation)
            if error:
                failures.append(invitation.invited_user.username)
    return failures


def _revoke_source(source):
    if source.status == CoStreamSource.Status.REVOKED:
        return ""
    if source.path:
        try:
            remove_native_path(source.path)
        except (NativeStreamingConfigurationError, NativeStreamingServiceError) as exc:
            return str(exc)
    source.status = CoStreamSource.Status.REVOKED
    source.publish_token = ""
    source.revoked_at = timezone.now()
    source.save(update_fields=(
        "status",
        "publish_token",
        "revoked_at",
        "updated_at",
    ))
    invitation = source.invitation
    if invitation.status == CoStreamInvitation.Status.ACCEPTED:
        invitation.status = CoStreamInvitation.Status.REVOKED
        invitation.responded_at = source.revoked_at
        invitation.save(update_fields=("status", "responded_at"))
    return ""


@login_required
def edit_scheduled_stream(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("channel"),
        pk=session_id,
        status=LiveSession.Status.SCHEDULED,
    )
    if not _can_manage_session(request.user, session) or not session.channel_id:
        raise PermissionDenied
    channels = managed_creator_channels(request.user)
    form = LiveSessionForm(
        request.POST or None,
        request.FILES or None,
        instance=session,
        channels=channels,
    )
    if request.method == "POST" and form.is_valid():
        updated_session = form.save(commit=False)
        updated_session.channel = form.cleaned_data["channel"] or session.channel
        if not can_manage_creator_channel(request.user, updated_session.channel):
            raise PermissionDenied
        updated_session.save()
        messages.success(request, "Scheduled stream updated.")
        return redirect("streams:my_channel")
    return render(request, "streams/schedule_stream.html", {
        "form": form,
        "editing": True,
        "session": session,
    })


@login_required
@require_POST
def cancel_scheduled_stream(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("channel"),
        pk=session_id,
        status=LiveSession.Status.SCHEDULED,
    )
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    session.status = LiveSession.Status.CANCELLED
    session.save(update_fields=("status", "updated_at"))
    messages.success(request, "Scheduled stream cancelled.")
    return redirect("streams:my_channel")


@login_required
@require_POST
def go_live(request, session_id):
    session = get_object_or_404(LiveSession, pk=session_id)
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    if session.status not in {
        LiveSession.Status.SCHEDULED,
        LiveSession.Status.FAILED,
    }:
        messages.error(request, "Only a scheduled or failed stream can be started.")
        return redirect("streams:stream_detail", session_id=session.pk)
    native_details = {}
    if session.provider == LiveSession.Provider.NATIVE:
        if session.native_path:
            try:
                remove_native_stream(session)
            except NativeStreamingConfigurationError as exc:
                messages.error(request, str(exc))
                return redirect("streams:stream_detail", session_id=session.pk)
            except NativeStreamingServiceError as exc:
                messages.error(request, str(exc))
                return redirect("streams:stream_detail", session_id=session.pk)
        try:
            native_details = provision_native_stream(session)
        except NativeStreamingConfigurationError as exc:
            messages.error(request, str(exc))
            return redirect("streams:stream_detail", session_id=session.pk)
        except NativeStreamingServiceError as exc:
            messages.error(request, str(exc))
            return redirect("streams:stream_detail", session_id=session.pk)
    start_time = timezone.now()
    is_native = session.provider == LiveSession.Provider.NATIVE
    session.status = LiveSession.Status.STARTING if is_native else LiveSession.Status.LIVE
    session.start_requested_at = start_time if is_native else None
    session.started_at = None if is_native else start_time
    session.ended_at = None
    update_fields = [
        "status",
        "start_requested_at",
        "started_at",
        "ended_at",
        "updated_at",
    ]
    for field, value in native_details.items():
        setattr(session, field, value)
        if field != "ingest_url":
            update_fields.append(field)
    session.save(update_fields=update_fields)
    if is_native:
        failed_sources = _provision_accepted_sources(session)
        if failed_sources:
            messages.warning(
                request,
                "The stream is starting, but participant source provisioning failed for: "
                + ", ".join(failed_sources),
            )
    if not is_native and session.channel_id:
        session.channel.is_live = True
        session.channel.save(update_fields=("is_live", "updated_at"))
    elif not is_native:
        CreatorChannel.objects.filter(user=session.creator).update(is_live=True)
    if is_native:
        messages.success(
            request,
            "Stream path is ready. Start your broadcaster; PlayTrace will confirm when the publisher connects.",
        )
    else:
        messages.success(request, "You are now live.")
    return redirect("streams:stream_detail", session_id=session.pk)


@login_required
@require_POST
def check_native_stream_status(request, session_id):
    session = get_object_or_404(LiveSession, pk=session_id)
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    if session.provider != LiveSession.Provider.NATIVE:
        return JsonResponse(
            {"status": session.status, "message": "This is not a native stream."},
            status=400,
        )
    if session.status != LiveSession.Status.STARTING:
        return JsonResponse({"status": session.status})

    status_error = ""
    try:
        is_ready = native_stream_is_ready(session)
    except (NativeStreamingConfigurationError, NativeStreamingServiceError) as exc:
        is_ready = False
        status_error = str(exc)
    now = timezone.now()
    if is_ready:
        updated = LiveSession.objects.filter(
            pk=session.pk,
            status=LiveSession.Status.STARTING,
        ).update(
            status=LiveSession.Status.LIVE,
            started_at=now,
            start_requested_at=None,
            updated_at=now,
        )
        if updated and session.channel_id:
            CreatorChannel.objects.filter(pk=session.channel_id).update(
                is_live=True,
                updated_at=now,
            )
        elif updated:
            CreatorChannel.objects.filter(user=session.creator).update(is_live=True)
        session.refresh_from_db()
        return JsonResponse({"status": session.status})

    timeout_seconds = max(
        1,
        int(getattr(settings, "PLAYTRACE_STREAM_START_TIMEOUT_SECONDS", 120)),
    )
    requested_at = session.start_requested_at or session.updated_at
    if (now - requested_at).total_seconds() < timeout_seconds:
        return JsonResponse(
            {
                "status": session.status,
                **({"message": status_error} if status_error else {}),
            },
            status=503 if status_error else 200,
        )

    cleanup_error = ""
    try:
        remove_native_stream(session)
    except (NativeStreamingConfigurationError, NativeStreamingServiceError) as exc:
        cleanup_error = str(exc)

    update_values = {
        "status": LiveSession.Status.FAILED,
        "start_requested_at": None,
        "ended_at": now,
        "native_playback_url": "",
        "native_hls_url": "",
        "updated_at": now,
    }
    if not cleanup_error:
        update_values.update({
            "native_path": None,
            "native_publish_token": "",
        })
    LiveSession.objects.filter(
        pk=session.pk,
        status=LiveSession.Status.STARTING,
    ).update(**update_values)
    if session.channel_id:
        still_live = LiveSession.objects.filter(
            channel_id=session.channel_id,
            status=LiveSession.Status.LIVE,
        ).exists()
        CreatorChannel.objects.filter(pk=session.channel_id).update(
            is_live=still_live,
            updated_at=now,
        )
    session.refresh_from_db()
    message = "Publisher did not connect before the startup timeout."
    if cleanup_error:
        message = (
            "Publisher did not connect and its MediaMTX path could not be removed. "
            "Retry cleanup before restarting."
        )
    if status_error:
        message = f"{message} Status check failed: {status_error}"
    if cleanup_error:
        message = f"{message} {cleanup_error}"
    return JsonResponse({"status": session.status, "message": message})


@login_required
@require_POST
def end_stream(request, session_id):
    session = get_object_or_404(LiveSession, pk=session_id)
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    if session.status not in {
        LiveSession.Status.STARTING,
        LiveSession.Status.LIVE,
        LiveSession.Status.FAILED,
    }:
        messages.error(request, "Only a starting, live, or failed stream can be ended.")
        return redirect("streams:stream_detail", session_id=session.pk)
    active_sources = CoStreamSource.objects.filter(
        invitation__session=session,
        status=CoStreamSource.Status.PROVISIONED,
    )
    for source in active_sources:
        error = _revoke_source(source)
        if error:
            messages.error(
                request,
                f"Could not revoke the co-stream source for "
                f"{source.invitation.invited_user.username}: {error}",
            )
            return redirect("streams:stream_detail", session_id=session.pk)
    if session.provider == LiveSession.Provider.NATIVE and session.native_path:
        try:
            remove_native_stream(session)
        except NativeStreamingConfigurationError as exc:
            messages.error(request, str(exc))
            return redirect("streams:stream_detail", session_id=session.pk)
        except NativeStreamingServiceError as exc:
            messages.error(request, str(exc))
            return redirect("streams:stream_detail", session_id=session.pk)
    session.status = LiveSession.Status.ENDED
    session.ended_at = timezone.now()
    session.start_requested_at = None
    session.native_path = None
    session.native_publish_token = ""
    session.native_playback_url = ""
    session.native_hls_url = ""
    session.viewer_connections.filter(disconnected_at__isnull=True).update(
        disconnected_at=timezone.now(),
    )
    session.viewer_count = 0
    session.save(update_fields=(
        "status", "ended_at", "start_requested_at", "native_path", "native_publish_token",
        "native_playback_url", "native_hls_url", "viewer_count", "updated_at",
    ))
    if session.channel_id:
        session.channel.is_live = session.channel.sessions.filter(
            status=LiveSession.Status.LIVE,
        ).exists()
        session.channel.save(update_fields=("is_live", "updated_at"))
    else:
        CreatorChannel.objects.filter(user=session.creator).update(
            is_live=LiveSession.objects.filter(
                creator=session.creator,
                status=LiveSession.Status.LIVE,
            ).exists(),
        )
    messages.success(request, "Stream ended.")
    return redirect("streams:my_channel")


def _broadcast_chat_message(message):
    from asgiref.sync import async_to_sync
    from channels.layers import get_channel_layer

    layer = get_channel_layer()
    if layer:
        async_to_sync(layer.group_send)(
            f"stream_{message.session_id}",
            {
                "type": "stream.chat_message",
                "message_id": message.pk,
                "author": message.author.username,
                "body": message.body,
                "created_at": message.created_at.isoformat(),
            },
        )


@login_required
@require_POST
def stream_chat_send(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("creator", "channel"),
        pk=session_id,
    )
    if not session.creator.is_active or (
        session.channel_id
        and (
            not session.channel.is_active
            or not session.channel.user.is_active
        )
    ):
        raise Http404
    if session.status != LiveSession.Status.LIVE:
        raise PermissionDenied
    body = request.POST.get("body", "").strip()
    if not body or len(body) > 500:
        messages.error(request, "Stream chat messages must contain 1-500 characters.")
        return redirect("streams:stream_detail", session_id=session.pk)
    recent_messages = StreamChatMessage.objects.filter(
        session=session,
        author=request.user,
        created_at__gte=timezone.now() - timedelta(seconds=60),
    ).count()
    if recent_messages >= 10:
        messages.error(request, "Chat rate limit reached. Please wait before posting again.")
        return redirect("streams:stream_detail", session_id=session.pk)
    message = StreamChatMessage.objects.create(
        session=session, author=request.user, body=body,
    )
    _broadcast_chat_message(message)
    return redirect("streams:stream_detail", session_id=session.pk)


@login_required
@require_POST
def stream_react(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("creator", "channel"),
        pk=session_id,
    )
    if not session.creator.is_active or (
        session.channel_id
        and (
            not session.channel.is_active
            or not session.channel.user.is_active
        )
    ):
        raise Http404
    if session.status != LiveSession.Status.LIVE:
        raise PermissionDenied
    emoji = request.POST.get("emoji", "").strip()[:12]
    if emoji:
        reaction, created = StreamReaction.objects.get_or_create(
            session=session, user=request.user, emoji=emoji,
        )
        if not created:
            reaction.delete()
    return redirect("streams:stream_detail", session_id=session.pk)


@login_required
@require_POST
def co_stream_invite(request, session_id):
    session = get_object_or_404(
        LiveSession.objects.select_related("creator", "channel"),
        pk=session_id,
    )
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    if session.status not in {
        LiveSession.Status.SCHEDULED,
        LiveSession.Status.STARTING,
        LiveSession.Status.LIVE,
    }:
        raise PermissionDenied
    username = request.POST.get("username", "").strip()
    invitee = get_object_or_404(get_user_model(), username=username)
    if (
        not invitee.is_active
        or invitee.role != User.Role.USER
        or invitee.is_superuser
    ):
        messages.error(request, "Only active player accounts can be invited.")
        return redirect("streams:stream_detail", session_id=session.pk)
    if invitee.pk == request.user.pk:
        messages.error(request, "You cannot invite yourself to co-stream.")
        return redirect("streams:stream_detail", session_id=session.pk)
    active_invitations = CoStreamInvitation.objects.filter(
        session=session,
        status__in=(
            CoStreamInvitation.Status.PENDING,
            CoStreamInvitation.Status.ACCEPTED,
        ),
    )
    if (
        not active_invitations.filter(invited_user=invitee).exists()
        and active_invitations.count() >= 3
    ):
        messages.error(request, "A session can have at most three active co-stream invitations.")
        return redirect("streams:stream_detail", session_id=session.pk)
    invite, created = CoStreamInvitation.objects.get_or_create(
        session=session,
        invited_user=invitee,
        defaults={"invited_by": request.user},
    )
    if not created and invite.status != CoStreamInvitation.Status.ACCEPTED:
        invite.invited_by = request.user
        invite.status = CoStreamInvitation.Status.PENDING
        invite.responded_at = None
        invite.save(update_fields=("invited_by", "status", "responded_at"))
    messages.success(request, f"Co-stream invitation sent to {invitee.username}.")
    return redirect("streams:stream_detail", session_id=session.pk)


@login_required
@require_POST
def co_stream_respond(request, invitation_id):
    invitation = get_object_or_404(
        CoStreamInvitation.objects.select_related("session"),
        pk=invitation_id,
        invited_user=request.user,
        status=CoStreamInvitation.Status.PENDING,
    )
    if (
        not invitation.session.creator.is_active
        or (
            invitation.session.channel_id
            and (
                not invitation.session.channel.is_active
                or not invitation.session.channel.user.is_active
            )
        )
    ):
        raise Http404
    if invitation.session.status not in {
        LiveSession.Status.SCHEDULED,
        LiveSession.Status.STARTING,
        LiveSession.Status.LIVE,
    }:
        raise PermissionDenied
    decision = request.POST.get("decision", "")
    if decision not in {
        CoStreamInvitation.Status.ACCEPTED, CoStreamInvitation.Status.DECLINED,
    }:
        messages.error(request, "Choose whether to accept or decline this invitation.")
    else:
        existing_source = CoStreamSource.objects.filter(
            invitation=invitation,
            status=CoStreamSource.Status.PROVISIONED,
        ).first()
        if decision == CoStreamInvitation.Status.DECLINED and existing_source:
            error = _revoke_source(existing_source)
            if error:
                messages.error(request, f"The source could not be revoked: {error}")
                return redirect("streams:stream_detail", session_id=invitation.session_id)
        invitation.status = decision
        invitation.responded_at = timezone.now()
        invitation.save(update_fields=("status", "responded_at"))
        if (
            decision == CoStreamInvitation.Status.ACCEPTED
            and invitation.session.provider == LiveSession.Provider.NATIVE
            and invitation.session.native_path
        ):
            _, error = _provision_invitation_source(invitation)
            if error:
                messages.error(
                    request,
                    f"Invitation accepted, but the participant source could not be provisioned: {error}",
                )
            else:
                messages.success(request, "Invitation accepted. Your private ingest settings are available.")
        elif (
            decision == CoStreamInvitation.Status.ACCEPTED
            and invitation.session.provider == LiveSession.Provider.NATIVE
        ):
            messages.success(
                request,
                "Invitation accepted. Your private source will be provisioned when the host starts.",
            )
        else:
            messages.success(request, f"Co-stream invitation {decision.lower()}.")
    return redirect("streams:stream_detail", session_id=invitation.session_id)


@login_required
def co_stream_inbox(request):
    invitations = CoStreamInvitation.objects.filter(
        invited_user=request.user,
        session__creator__is_active=True,
    ).filter(
        Q(session__channel__isnull=True)
        | Q(
            session__channel__is_active=True,
            session__channel__user__is_active=True,
        ),
    ).select_related("session", "session__creator", "session__channel")
    return render(request, "streams/co_stream_inbox.html", {
        "invitations": invitations,
    })


@login_required
def co_stream_source_detail(request, source_id):
    source = get_object_or_404(
        CoStreamSource.objects.select_related(
            "invitation__session__creator",
            "invitation__session__channel",
            "invitation__invited_user",
        ),
        pk=source_id,
        invitation__invited_user=request.user,
        invitation__status=CoStreamInvitation.Status.ACCEPTED,
        status=CoStreamSource.Status.PROVISIONED,
    )
    session = source.invitation.session
    if (
        request.user.role != User.Role.USER
        or not session.creator.is_active
        or session.status not in {
            LiveSession.Status.STARTING,
            LiveSession.Status.LIVE,
        }
        or (
            session.channel_id
            and (
                not session.channel.is_active
                or not session.channel.user.is_active
            )
        )
    ):
        raise Http404
    try:
        ingest_url = co_stream_source_ingest_url(source)
    except NativeStreamingConfigurationError as exc:
        return render(
            request,
            "streams/co_stream_source.html",
            {"source": source, "ingest_url": "", "streaming_error": str(exc)},
            status=503,
        )
    return render(request, "streams/co_stream_source.html", {
        "source": source,
        "ingest_url": ingest_url,
        "streaming_error": "",
    })


@login_required
@require_POST
def revoke_co_stream_source(request, source_id):
    source = get_object_or_404(
        CoStreamSource.objects.select_related("invitation__session"),
        pk=source_id,
    )
    if not _can_manage_session(request.user, source.invitation.session):
        raise PermissionDenied
    error = _revoke_source(source)
    if error:
        messages.error(request, f"The participant source could not be revoked: {error}")
    else:
        messages.success(request, "Participant source revoked.")
    return redirect(
        "streams:stream_detail",
        session_id=source.invitation.session_id,
    )


@login_required
@require_POST
def retry_co_stream_source(request, source_id):
    source = get_object_or_404(
        CoStreamSource.objects.select_related(
            "invitation__session",
            "invitation__invited_user",
        ),
        pk=source_id,
        status=CoStreamSource.Status.FAILED,
        invitation__status=CoStreamInvitation.Status.ACCEPTED,
    )
    session = source.invitation.session
    if not _can_manage_session(request.user, session):
        raise PermissionDenied
    if (
        session.provider != LiveSession.Provider.NATIVE
        or session.status not in {LiveSession.Status.STARTING, LiveSession.Status.LIVE}
        or not source.invitation.invited_user.is_active
    ):
        raise PermissionDenied
    _, error = _provision_invitation_source(source.invitation)
    if error:
        messages.error(request, f"Participant source retry failed: {error}")
    else:
        messages.success(
            request,
            f"Participant source provisioned for {source.invitation.invited_user.username}.",
        )
    return redirect("streams:stream_detail", session_id=session.pk)
