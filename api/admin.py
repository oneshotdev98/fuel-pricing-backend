from django.contrib import admin

from api.models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    """Admin configuration for FuelStation model."""

    list_display = ('name', 'city', 'state', 'retail_price', 'latitude', 'longitude')
    list_filter = ('state',)
    search_fields = ('name', 'city', 'address', 'opis_id')
    readonly_fields = ('opis_id',)
    list_per_page = 50
