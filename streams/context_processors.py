from streams.permissions import managed_creator_channels
from streams.models import CreatorChannel


def creator_channels(request):
    if not request.user.is_authenticated:
        return {"creator_channels": (), "has_creator_channel": False}
    return {
        "creator_channels": managed_creator_channels(request.user),
        "has_creator_channel": CreatorChannel.objects.filter(
            user=request.user,
        ).exists(),
    }
