from django.contrib import admin

from lfg.models import LFGListing, LFGReport, LFGRequest


class LFGRequestInline(admin.TabularInline):
    model = LFGRequest
    extra = 0
    readonly_fields = ("user", "status", "created_at", "updated_at")
    can_delete = False


@admin.register(LFGListing)
class LFGListingAdmin(admin.ModelAdmin):
    list_display = ("title", "game", "creator", "region", "is_open", "expires_at")
    list_filter = ("is_open", "skill_level", "game")
    search_fields = ("title", "creator__username", "game__title", "region")
    inlines = (LFGRequestInline,)


@admin.register(LFGReport)
class LFGReportAdmin(admin.ModelAdmin):
    list_display = ("listing", "reporter", "reason", "status", "created_at", "reviewer")
    list_filter = ("status", "reason")
    search_fields = ("listing__title", "reporter__username", "details")
    readonly_fields = ("listing", "reporter", "reason", "details", "created_at")