from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    ItemTypeViewSet,
    LocationViewSet,
    CargoUnitViewSet,
    TruckViewSet,
    ShipmentViewSet,
)

router = DefaultRouter()
router.register(r'item-types', ItemTypeViewSet)
router.register(r'locations', LocationViewSet)
router.register(r'cargo-units', CargoUnitViewSet)
router.register(r'trucks', TruckViewSet)
router.register(r'shipments', ShipmentViewSet)

urlpatterns = [
    path('', include(router.urls)),
]
