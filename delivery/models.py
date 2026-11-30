from __future__ import annotations

from django.db import models
from django.core.exceptions import ValidationError
from decimal import Decimal


class ItemType(models.Model):
    """Catalog of products and packaging materials (capacity items)."""
    name = models.CharField(max_length=255, verbose_name="Name")
    sku = models.CharField(max_length=50, unique=True, verbose_name="SKU")
    icon = models.CharField(max_length=20, default="📦", verbose_name="Icon")
    is_container = models.BooleanField(
        default=False,
        verbose_name="Is container/packaging (Capacity Item)?"
    )
    # Dimensions and weight of a single unit (or empty container)
    weight_kg = models.DecimalField(max_digits=10, decimal_places=3, verbose_name="Weight (kg)")
    volume_m3 = models.DecimalField(max_digits=10, decimal_places=4, verbose_name="Volume (m³)")

    # Fields applicable only to capacity items (container limits)
    max_load_weight_kg = models.DecimalField(
        max_digits=10, decimal_places=3, null=True, blank=True,
        verbose_name="Max load weight (kg)"
    )
    max_inner_volume_m3 = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True,
        verbose_name="Max inner volume (m³)"
    )

    def clean(self):
        if self.is_container and (self.max_load_weight_kg is None or
                                  self.max_inner_volume_m3 is None):
            raise ValidationError("Container items must define max load weight and max inner volume.")

        if self.is_container and self.max_load_weight_kg > self.weight_kg:
            raise ValidationError("Container max load weight must be less than weight")

        if self.is_container and self.max_inner_volume_m3 > self.volume_m3:
            raise ValidationError("Container max inner volume must be less than volume")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        prefix = "[Container]" if self.is_container else "[Product]"
        return f"{prefix} {self.name} ({self.sku})"


class Location(models.Model):
    """Supply chain nodes: Factories, Regional Warehouses, Stores."""

    class LocationType(models.TextChoices):
        FACTORY = 'FACTORY', 'Factory'
        WAREHOUSE = 'WAREHOUSE', 'Regional Warehouse'
        STORE = 'STORE', 'Store'

    LOCATION_ICONS = {
        LocationType.FACTORY: '🏭',
        LocationType.WAREHOUSE: '🏢',
        LocationType.STORE: '🏪',
    }

    name = models.CharField(max_length=255, verbose_name="Name")
    location_type = models.CharField(
        max_length=20, choices=LocationType.choices, verbose_name="Location Type"
    )
    address = models.TextField(verbose_name="Address")

    @property
    def icon(self) -> str:
        return self.LOCATION_ICONS.get(self.location_type, '📍')

    def __str__(self):
        return f"{self.get_location_type_display()}: {self.name}"


class CargoUnit(models.Model):
    """
    A specific physical unit of cargo (product batch or packaging container).
    Implements recursive nesting: Product -> Box -> Pallet.
    """
    item_type = models.ForeignKey(
        ItemType, on_delete=models.PROTECT, verbose_name="Item Type"
    )
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='contents', verbose_name="Contained Inside (Container)"
    )
    quantity = models.PositiveIntegerField(
        default=1, verbose_name="Quantity (for identical items inside a container)"
    )
    current_location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Current Location"
    )
    destination = models.ForeignKey(
        Location,
        on_delete=models.PROTECT,
        related_name='destined_cargo',
        verbose_name="Target Destination"
    )
    barcode = models.CharField(
        max_length=100, unique=True, null=True, blank=True,
        verbose_name="Barcode / Pallet SSCC"
    )

    @property
    def total_weight(self) -> Decimal:
        """Recursively calculates total weight including all nested contents."""
        own_weight = self.item_type.weight_kg * self.quantity
        children_weight = sum((child.total_weight for child in self.contents.all()), Decimal('0.000'))
        return own_weight + children_weight

    @property
    def total_volume(self) -> Decimal:
        """
        Calculates external volume of this unit.
        If it is a container, its external volume is fixed by its own dimensions.
        """
        return self.item_type.volume_m3 * self.quantity

    def clean(self):
        # Containers must always have quantity == 1
        if self.item_type and self.item_type.is_container and self.quantity != 1:
            raise ValidationError({
                "quantity": f"Container '{self.item_type.name}' must have a quantity of 1 (got {self.quantity})."
            })
        if self.parent:
            # 1. Ensure parent is a container
            if not self.parent.item_type.is_container:
                raise ValidationError("Cannot place cargo inside an item that is not a container.")

            # 2. Prevent circular nesting
            if self.pk and self.parent.pk == self.pk:
                raise ValidationError("A container cannot be placed inside itself.")

            # 3. Location check: child and parent container must be at the same location
            if self.current_location and self.parent.current_location:
                if self.current_location != self.parent.current_location:
                    raise ValidationError(
                        f"Location mismatch! Cargo is at '{self.current_location.name}', "
                        f"but target container is at '{self.parent.current_location.name}'."
                    )
            elif self.parent.current_location and not self.current_location:
                # Auto-assign parent's location if child's location was unassigned
                self.current_location = self.parent.current_location
            elif self.current_location and not self.parent.current_location:
                raise ValidationError(
                    f"Cannot pack cargo from '{self.current_location.name}' into a container with no assigned location.")

            # 4. Capacity checks (weight & volume)
            siblings = self.parent.contents.exclude(pk=self.pk) if self.pk else self.parent.contents.all()

            current_children_weight = sum((item.total_weight for item in siblings), Decimal('0.000'))
            current_children_volume = sum((item.total_volume for item in siblings), Decimal('0.000'))

            # Calculate weight & volume of the item being added
            # Note: if self is a new unsaved container, its contents are empty, so weight = own_weight
            self_weight = self.total_weight if self.pk else (self.item_type.weight_kg * self.quantity)
            self_volume = self.total_volume

            max_weight = self.parent.item_type.max_load_weight_kg or Decimal('0.000')
            max_volume = self.parent.item_type.max_inner_volume_m3 or Decimal('0.0000')

            if current_children_weight + self_weight > max_weight:
                raise ValidationError(
                    f"Container weight limit exceeded! Max: {max_weight} kg, "
                    f"Attempted: {current_children_weight + self_weight} kg."
                )

            if current_children_volume + self_volume > max_volume:
                raise ValidationError(
                    f"Container volume limit exceeded! Max: {max_volume} m³, "
                    f"Attempted: {current_children_volume + self_volume} m³."
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def update_location_recursively(self, new_location):
        """Updates current_location for this unit and all nested descendants."""
        self.current_location = new_location
        super().save(update_fields=['current_location'])
        for child in self.contents.all():
            child.update_location_recursively(new_location)

    def __str__(self):
        return f"{self.item_type.name} (x{self.quantity}) [ID: {self.id}]"


class Truck(models.Model):
    """Freight vehicles."""
    license_plate = models.CharField(max_length=20, unique=True, verbose_name="License Plate")
    model_name = models.CharField(max_length=100, verbose_name="Make/Model")
    max_weight_kg = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Max Payload (kg)")
    max_volume_m3 = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Cargo Volume (m³)")

    def __str__(self):
        return f"{self.model_name} ({self.license_plate})"


class Shipment(models.Model):
    """Trip / Cargo transit between two locations."""

    class Status(models.TextChoices):
        PLANNED = 'PLANNED', 'Planned'
        IN_TRANSIT = 'IN_TRANSIT', 'In Transit'
        DELIVERED = 'DELIVERED', 'Delivered'

    truck = models.ForeignKey(Truck, on_delete=models.PROTECT, verbose_name="Truck")
    origin = models.ForeignKey(
        Location, on_delete=models.PROTECT, related_name='outgoing_shipments',
        verbose_name="Origin"
    )
    destination = models.ForeignKey(
        Location, on_delete=models.PROTECT, related_name='incoming_shipments',
        verbose_name="Destination"
    )
    cargo_units = models.ManyToManyField(CargoUnit, related_name='shipments', verbose_name="Loaded Cargo")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED)
    departure_time = models.DateTimeField(null=True, blank=True, verbose_name="Departure Time")
    arrival_time = models.DateTimeField(null=True, blank=True, verbose_name="Arrival Time")

    def clean(self):
        if self.origin.location_type == Location.LocationType.STORE:
            raise ValidationError("A store cannot be the origin of a shipment.")

        if ( self.origin.location_type == Location.LocationType.FACTORY and
             self.destination.location_type == Location.LocationType.STORE ):
            raise ValidationError("Factories can only ship directly to Regional Warehouses.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Shipment #{self.id}: {self.origin.name} -> {self.destination.name} ({self.truck.license_plate})"

    def get_mci_items(self) -> list[CargoUnit]:
        """
        Returns a list of Most Consolidated Items (MCI) loaded in this shipment
        across any nesting depth (Product -> Box -> Pallet -> Bulk, etc.)
        """
        mci_items: list[CargoUnit] = []

        def get_subtree_info(unit: CargoUnit) -> tuple[bool, set[tuple[int | None, int]]]:
            """"
            Recursively goes through the subtree and returns:
            1) has_product: whether we have at least one product in the node or in its child nodes (2.2)
            2) routes: set of tuples with (current_location_id, destination_id) in the subtree (2.4)
            """
            routes = {(unit.current_location_id, unit.destination_id)}

            # Node is a Product
            if not unit.item_type.is_container:
                return True, routes

            has_product = False
            for child in unit.contents.select_related('item_type').all():
                child_has_product, child_routes = get_subtree_info(child)
                if child_has_product:
                    has_product = True
                routes.update(child_routes)

            return has_product, routes

        def dfs(unit: CargoUnit)-> None:
            """
            Check the tree using Depth-First Search(DFS)
            :param unit: Root node, to start search in depth
            :return: nothing
            """
            # Node is a Product
            if not unit.item_type.is_container:
                mci_items.append(unit)
                return

            # Node is a container -> check the subtree recursively
            has_product, routes = get_subtree_info(unit)

            # Empty container -> cannot be MCI
            if not has_product:
                return

            # All nested items share the exact same current_location & destination
            if len(routes) == 1:
                mci_items.append(unit)
                # No need to continue the search
                return

            # Mixed start/end locations inside -> check direct children recursively
            for child in unit.contents.all():
                dfs(child)

        # Start the search by all root items (if we have multiple)
        for root_unit in self.cargo_units.select_related('item_type').all():
            dfs(root_unit)

        return mci_items
