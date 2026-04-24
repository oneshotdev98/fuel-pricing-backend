from django.urls import path
from api.views import RouteView, RouteMapView

urlpatterns = [
    path('route/', RouteView.as_view(), name='route'),
    path('route/map/', RouteMapView.as_view(), name='route-map'),
]
