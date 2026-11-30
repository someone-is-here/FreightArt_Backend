from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import ItemType, Location, CargoUnit, Truck, Shipment


class DjangoValidationMixin:
    """Converts Django model ValidationErrors into clean DRF 400 Bad Request errors."""
    def _format_django_error(self, exc):
        if hasattr(exc, 'message_dict'):
            # If the error is only model-wide (__all__), return a flat list of strings
            if list(exc.message_dict.keys()) == ['__all__']:
                return exc.message_dict['__all__']
            return exc.message_dict
        return exc.messages

    def create(self, validated_data):
        try:
            return super().create(validated_data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(self._format_django_error(exc))

    def update(self, instance, validated_data):
        try:
            return super().update(instance, validated_data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(self._format_django_error(exc))



class ItemTypeSerializer(DjangoValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = ItemType
        fields = '__all__'


class LocationSerializer(DjangoValidationMixin, serializers.ModelSerializer):
    icon = serializers.ReadOnlyField()

    class Meta:
        model = Location
        fields = ['id', 'name', 'location_type', 'icon', 'address']


class CargoUnitSerializer(DjangoValidationMixin, serializers.ModelSerializer):
    # Read-only computed properties from the model
    total_weight = serializers.DecimalField(max_digits=10, decimal_places=3, read_only=True)
    total_volume = serializers.DecimalField(max_digits=10, decimal_places=4, read_only=True)

    class Meta:
        model = CargoUnit
        fields = [
            'id', 'item_type', 'parent', 'quantity',
            'current_location', 'destination', 'barcode', 'total_weight', 'total_volume'
        ]


class TruckSerializer(DjangoValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = Truck
        fields = '__all__'


class ShipmentSerializer(DjangoValidationMixin, serializers.ModelSerializer):
    mci_item_ids = serializers.SerializerMethodField()

    class Meta:
        model = Shipment
        fields = '__all__'

    def get_mci_item_ids(self, obj):
        return [unit.id for unit in obj.get_mci_items()]
