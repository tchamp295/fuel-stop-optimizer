from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=255, allow_blank=False)
    finish = serializers.CharField(max_length=255, allow_blank=False)
