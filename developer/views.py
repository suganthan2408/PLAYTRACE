from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST

from admin.models import BugActivity, BugReport, Build, FixSubmission, BugComment
from admin.notifications import notify_admins, notify_bug_comment
from developer.forms import FixSubmissionForm, InvestigationForm
from user.models import User
from admin.forms import CommentForm
from admin.workflow import record_audit


def developer_required(view):
    @login_required
    def wrapped(request, *args, **kwargs):
        if request.user.role != User.Role.DEVELOPER:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


@developer_required
def dashboard(request):
    bugs = BugReport.objects.filter(developer=request.user).select_related("game", "reporter")
    return render(request, "developer/dashboard.html", {
        "bugs": bugs,
        "active_count": bugs.exclude(
            status__in=(BugReport.Status.VERIFIED, BugReport.Status.CLOSED),
        ).count(),
    })


@developer_required
def bug_detail(request, bug_id):
    bug = get_object_or_404(
        BugReport.objects.select_related("game", "reporter").prefetch_related(
            "activities", "comments__author", "fix_submissions__builds__reviews",
            "fix_submissions__builds__releases",
        ),
        pk=bug_id,
        developer=request.user,
    )
    investigation_form = InvestigationForm(request.POST or None, instance=bug)
    fix_form = FixSubmissionForm(prefix="fix")
    comment_form = CommentForm(
        request.POST
        if request.method == "POST" and request.POST.get("action") == "add_comment"
        else None,
    )
    if request.method == "POST" and request.POST.get("action") == "start_work":
        with transaction.atomic():
            bug = get_object_or_404(
                BugReport.objects.select_for_update(),
                pk=bug.pk,
                developer=request.user,
            )
            if bug.status == BugReport.Status.TRIAGED:
                bug.status = BugReport.Status.IN_PROGRESS
                bug.save(update_fields=("status", "updated_at"))
                BugActivity.objects.create(
                    bug=bug, actor=request.user, message="Developer started investigation.",
                )
                record_audit(
                    request.user, "bug_start_investigation", "bug", bug.pk,
                    bug.reference,
                )
                messages.success(request, "This bug is now in progress. You can submit a fix when ready.")
            else:
                messages.error(request, "This bug is not waiting to be started.")
        return redirect("developer:bug_detail", bug_id=bug.pk)
    if request.method == "POST" and request.POST.get("action") == "save_notes":
        investigation_form = InvestigationForm(request.POST, instance=bug)
        if investigation_form.is_valid():
            investigation_form.save()
            BugActivity.objects.create(
                bug=bug, actor=request.user, message="Developer investigation notes updated.",
            )
            record_audit(
                request.user, "bug_investigation_notes", "bug", bug.pk,
                bug.reference,
            )
            messages.success(request, "Investigation notes saved.")
            return redirect("developer:bug_detail", bug_id=bug.pk)
    if request.method == "POST" and request.POST.get("action") == "submit_fix":
        fix_form = FixSubmissionForm(request.POST, request.FILES, prefix="fix")
        if bug.status != BugReport.Status.IN_PROGRESS:
            messages.error(request, "This bug must be in progress before a fix can be submitted.")
        elif fix_form.is_valid():
            with transaction.atomic():
                submission = fix_form.save(commit=False)
                submission.bug = bug
                submission.developer = request.user
                submission.save()
                Build.objects.create(
                    game=bug.game,
                    bug=bug,
                    fix_submission=submission,
                    submitter=request.user,
                    version=fix_form.cleaned_data["version"],
                    artifact=fix_form.cleaned_data.get("artifact") or "",
                )
                bug.status = BugReport.Status.FIX_SUBMITTED
                bug.save(update_fields=("status", "updated_at"))
                BugActivity.objects.create(
                    bug=bug, actor=request.user, message="Fix and build submitted for QA.",
                )
                record_audit(
                    request.user, "bug_fix_submitted", "bug", bug.pk,
                    f"{bug.reference}; build v{fix_form.cleaned_data['version']}",
                )
            notify_admins(
                f"Fix submitted: {bug.title}",
                f"{request.user.username} submitted a build for QA on {bug.game.title}.",
                bug=bug,
            )
            messages.success(request, "Fix and build submitted for QA review.")
            return redirect("developer:bug_detail", bug_id=bug.pk)
    if request.method == "POST" and request.POST.get("action") == "add_comment":
        if comment_form.is_valid():
            with transaction.atomic():
                comment = comment_form.save(commit=False)
                comment.bug = bug
                comment.author = request.user
                comment.save()
                BugActivity.objects.create(
                    bug=bug, actor=request.user,
                    message=f"Developer {request.user.username} added a comment.",
                )
                record_audit(
                    request.user, "bug_comment", "bug", bug.pk,
                    "Developer added a comment.",
                )
                notify_bug_comment(bug, request.user)
            messages.success(request, "Comment added.")
            return redirect("developer:bug_detail", bug_id=bug.pk)
            return redirect("developer:bug_detail", bug_id=bug.pk)
    return render(request, "developer/bug_detail.html", {
        "bug": bug,
        "investigation_form": investigation_form,
        "fix_form": fix_form,
        "comment_form": comment_form,
    })
