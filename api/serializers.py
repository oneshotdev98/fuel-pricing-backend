from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        help_text="Start location: address/city or 'lat,lon' format"
    )
    end = serializers.CharField(
        help_text="End location: address/city or 'lat,lon' format"
    )
