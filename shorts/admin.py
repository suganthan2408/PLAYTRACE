from django.contrib import admin

from shorts.models import Short, ShortComment, ShortLike, ShortReport


@admin.register(Short)
class ShortAdmin(admin.ModelAdmin):
    list_display = ("title", "creator", "is_published", "moderation_status", "created_at")
    list_filter = ("is_published", "moderation_status", "created_at")
    search_fields = ("title", "creator__username")


admin.site.register((ShortComment, ShortLike, ShortReport))
