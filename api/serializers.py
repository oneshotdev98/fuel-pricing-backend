from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    """Validates incoming route request data."""

    start = serializers.CharField(
        max_length=200,
        help_text="Start location: address/city or 'lat,lon' format",
    )
    end = serializers.CharField(
        max_length=200,
        help_text="End location: address/city or 'lat,lon' format",
    )
