import mimetypes
from pathlib import PurePosixPath

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, Http404
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from shorts.models import Short, ShortComment, ShortLike, ShortReport
from shorts.forms import ShortEditForm, ShortUploadForm, ShortCommentForm
from streams.models import CreatorChannel
from streams.permissions import can_manage_creator_channel, managed_creator_channels


def _public_shorts():
    return Short.objects.filter(
        is_published=True,
        processing_status=Short.ProcessingStatus.READY,
        moderation_status=Short.ModerationStatus.CLEAR,
        creator__is_active=True,
    ).filter(
        Q(creator__creator_channel__isnull=True)
        | Q(
            creator__creator_channel__is_active=True,
            creator__creator_channel__user__is_active=True,
        )
    )


def _can_manage_short(user, short):
    if not user.is_authenticated or not user.is_active:
        return False
    try:
        channel = short.creator.creator_channel
    except CreatorChannel.DoesNotExist:
        return user.role == "USER" and short.creator_id == user.pk
    return can_manage_creator_channel(user, channel)


def _manageable_shorts(user):
    if not user.is_authenticated or not user.is_active or user.role != "USER":
        return Short.objects.none()
    channels = managed_creator_channels(user)
    return Short.objects.filter(
        Q(creator__creator_channel__in=channels)
        | Q(creator=user, creator__creator_channel__isnull=True),
    ).select_related("creator", "game").distinct()


def _short_response(request, short, field):
    if not field or not field.name:
        raise Http404
    if not _public_shorts().filter(pk=short.pk).exists() and not _can_manage_short(
        request.user, short,
    ):
        raise Http404
    content_type = mimetypes.guess_type(field.name)[0] or "application/octet-stream"
    try:
        media_file = field.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    return FileResponse(media_file, content_type=content_type)


def protected_short_media(request, short_id, kind):
    short = get_object_or_404(Short, pk=short_id)
    if kind == "video":
        return _short_response(request, short, short.video)
    if kind == "thumbnail":
        return _short_response(request, short, short.thumbnail)
    raise PermissionDenied


def protected_short_media_by_path(request, filename):
    path = PurePosixPath(filename).as_posix()
    short = get_object_or_404(
        Short.objects.filter(
            Q(video=path) | Q(thumbnail=path),
        ).distinct(),
    )
    field = short.video if short.video.name == path else short.thumbnail
    return _short_response(request, short, field)


def shorts_feed(request):
    shorts = _public_shorts().select_related(
        "creator__profile", "game",
    )
    search = request.GET.get("q", "").strip()
    if search:
        shorts = shorts.filter(
            Q(title__icontains=search) | Q(hashtags__icontains=search),
        )
    tag = request.GET.get("tag", "").strip()
    if tag:
        shorts = shorts.filter(hashtags__icontains=tag)
    page = Paginator(shorts, 12).get_page(request.GET.get("page"))
    liked_ids = set()
    if request.user.is_authenticated:
        liked_ids = set(
            ShortLike.objects.filter(user=request.user, short__in=page.object_list)
            .values_list("short_id", flat=True)
        )
    return render(request, "shorts/feed.html", {
        "shorts": page,
        "search": search,
        "selected_tag": tag,
        "liked_ids": liked_ids,
    })


def short_detail(request, short_id):
    short = get_object_or_404(Short.objects.select_related("creator__profile", "game"), pk=short_id)
    is_public = _public_shorts().filter(pk=short.pk).exists()
    if not is_public and not _can_manage_short(request.user, short):
        raise Http404
    if is_public:
        short.view_count += 1
        short.save(update_fields=("view_count",))
    comments = ShortComment.objects.filter(short=short, is_deleted=False, reply_to=None).select_related(
        "author__profile"
    ).prefetch_related("replies__author__profile")
    liked = request.user.is_authenticated and ShortLike.objects.filter(
        short=short, user=request.user,
    ).exists()
    try:
        creator_channel = short.creator.creator_channel
    except CreatorChannel.DoesNotExist:
        creator_channel = None
    comment_form = ShortCommentForm()
    return render(request, "shorts/detail.html", {
        "short": short,
        "comments": comments,
        "liked": liked,
        "like_count": short.likes.count(),
        "comment_form": comment_form,
        "is_public": is_public,
        "creator_channel": creator_channel,
    })


@login_required
def upload_short(request):
    channels = managed_creator_channels(request.user)
    if not channels.exists():
        if request.user.role == "USER" and not hasattr(request.user, "creator_channel"):
            messages.info(request, "Create a creator channel before uploading clips.")
            return redirect("streams:create_channel")
        raise PermissionDenied
    form = ShortUploadForm(request.POST or None, request.FILES or None, channels=channels)
    if request.method == "POST" and form.is_valid():
        short = form.save(commit=False)
        short.creator = form.cleaned_data["creator_channel"].user
        short.is_published = False
        short.processing_status = Short.ProcessingStatus.QUEUED
        short.processing_error = ""
        short.save()
        from shorts.tasks import enqueue_short_processing

        error = enqueue_short_processing(short)
        if error:
            messages.error(request, f"Clip saved as a private draft, but processing was not queued: {error}")
        elif not settings.CELERY_BROKER_URL:
            messages.success(request, "Clip saved as a private draft. Media processing completed locally.")
        else:
            messages.success(request, "Clip saved as a private draft. Media processing has been queued.")
        return redirect("shorts:manage")
    return render(request, "shorts/upload.html", {"form": form})


@login_required
def manage_shorts(request):
    if request.user.role != "USER":
        raise PermissionDenied
    channels = managed_creator_channels(request.user)
    shorts = _manageable_shorts(request.user)
    return render(request, "shorts/manage.html", {
        "shorts": shorts,
        "creator_channels": channels,
    })


@login_required
def edit_short(request, short_id):
    short = get_object_or_404(Short, pk=short_id)
    if not _can_manage_short(request.user, short):
        raise PermissionDenied
    form = ShortEditForm(request.POST or None, request.FILES or None, instance=short)
    if request.method == "POST" and form.is_valid():
        old_video_name = short.video.name
        has_replacement_video = bool(request.FILES.get("video"))
        short = form.save(commit=False)
        if has_replacement_video:
            short.is_published = False
            short.processing_status = Short.ProcessingStatus.QUEUED
            short.processing_error = ""
            short.processed_at = None
        short.save()
        if has_replacement_video:
            if old_video_name and old_video_name != short.video.name:
                short.video.storage.delete(old_video_name)
            from shorts.tasks import enqueue_short_processing

            error = enqueue_short_processing(short)
            if error:
                messages.error(request, f"Clip updated as a private draft, but processing was not queued: {error}")
            else:
                messages.success(request, "Replacement clip saved as a private draft and queued for processing.")
        else:
            messages.success(request, "Clip details updated.")
        return redirect("shorts:manage")
    return render(request, "shorts/edit.html", {"form": form, "short": short})


@login_required
@require_POST
def publish_short(request, short_id):
    short = get_object_or_404(Short, pk=short_id)
    if not _can_manage_short(request.user, short):
        raise PermissionDenied
    if short.processing_status != Short.ProcessingStatus.READY:
        messages.error(request, "This clip must finish media processing before it can be published.")
        return redirect("shorts:manage")
    if short.moderation_status != Short.ModerationStatus.CLEAR:
        messages.error(request, "This clip cannot be published while it is under moderation.")
        return redirect("shorts:manage")
    try:
        channel = short.creator.creator_channel
    except CreatorChannel.DoesNotExist:
        raise PermissionDenied
    if not can_manage_creator_channel(request.user, channel):
        raise PermissionDenied
    short.is_published = True
    short.save(update_fields=("is_published", "updated_at"))
    messages.success(request, "Clip published to Shorts.")
    return redirect("shorts:manage")


@login_required
@require_POST
def retry_short_processing(request, short_id):
    short = get_object_or_404(Short, pk=short_id)
    if not _can_manage_short(request.user, short):
        raise PermissionDenied
    if short.is_published:
        raise PermissionDenied
    if short.processing_status != Short.ProcessingStatus.FAILED:
        messages.error(request, "Only clips with failed processing can be retried.")
        return redirect("shorts:manage")
    short.processing_status = Short.ProcessingStatus.QUEUED
    short.processing_error = ""
    short.save(update_fields=("processing_status", "processing_error", "updated_at"))
    from shorts.tasks import enqueue_short_processing

    error = enqueue_short_processing(short)
    if error:
        messages.error(request, f"Clip processing could not be queued: {error}")
    elif not settings.CELERY_BROKER_URL:
        messages.success(request, "Clip media processing completed locally.")
    else:
        messages.success(request, "Clip media processing has been queued again.")
    return redirect("shorts:manage")


@login_required
@require_POST
def unpublish_short(request, short_id):
    short = get_object_or_404(Short, pk=short_id)
    if not _can_manage_short(request.user, short):
        raise PermissionDenied
    short.is_published = False
    short.save(update_fields=("is_published", "updated_at"))
    messages.success(request, "Clip unpublished.")
    return redirect("shorts:manage")


@login_required
@require_POST
def toggle_like(request, short_id):
    short = get_object_or_404(_public_shorts(), pk=short_id)
    like, created = ShortLike.objects.get_or_create(short=short, user=request.user)
    if not created:
        like.delete()
    return redirect("shorts:detail", short_id=short.pk)


@login_required
@require_POST
def add_comment(request, short_id):
    short = get_object_or_404(_public_shorts(), pk=short_id)
    form = ShortCommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.short = short
        comment.author = request.user
        reply_to_id = request.POST.get("reply_to")
        if reply_to_id and reply_to_id.isdigit():
            comment.reply_to = get_object_or_404(
                ShortComment,
                pk=int(reply_to_id),
                short=short,
                is_deleted=False,
                reply_to=None,
            )
        comment.save()
    return redirect("shorts:detail", short_id=short.pk)


@login_required
@require_POST
def delete_short(request, short_id):
    short = get_object_or_404(Short, pk=short_id)
    if not _can_manage_short(request.user, short):
        raise PermissionDenied
    short.delete()
    messages.success(request, "Short deleted.")
    return redirect("shorts:feed")


@login_required
@require_POST
def report_short(request, short_id):
    short = get_object_or_404(_public_shorts(), pk=short_id)
    if short.creator_id == request.user.pk:
        raise PermissionDenied
    reason = request.POST.get("reason", "").strip()
    if reason not in ShortReport.Reason.values:
        messages.error(request, "Choose a valid report reason.")
        return redirect("shorts:detail", short_id=short.pk)
    details = request.POST.get("details", "").strip()[:500]
    report, created = ShortReport.objects.get_or_create(
        short=short,
        reporter=request.user,
        defaults={"reason": reason, "details": details},
    )
    if not created:
        report.reason = reason
        report.details = details
        report.save(update_fields=("reason", "details"))
    short.moderation_status = Short.ModerationStatus.UNDER_REVIEW
    short.save(update_fields=("moderation_status", "updated_at"))
    messages.success(request, "Short reported.")
    return redirect("shorts:feed")
