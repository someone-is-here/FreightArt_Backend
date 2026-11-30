from decimal import Decimal, InvalidOperation

import openpyxl
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl.worksheet.datavalidation import DataValidation
from rest_framework import viewsets, status
from .models import ItemType, Location, CargoUnit, Truck, Shipment
from .serializers import (
    ItemTypeSerializer,
    LocationSerializer,
    CargoUnitSerializer,
    TruckSerializer,
    ShipmentSerializer,
)

from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.response import Response


class ItemTypeViewSet(viewsets.ModelViewSet):
    queryset = ItemType.objects.all().order_by('id')
    serializer_class = ItemTypeSerializer

    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Generates an .xlsx template with built-in dropdown lists for icon and is_container."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "ItemTypes"

        headers = [
            "name",
            "sku",
            "icon",
            "is_container",
            "weight_kg",
            "volume_m3",
            "max_load_weight_kg",
            "max_inner_volume_m3",
        ]
        ws.append(headers)

        # Example rows
        ws.append(["Milk 1L", "MILK-001", "🥛", False, 1.050, 0.0011, None, None])
        ws.append(["Cardboard Box", "BOX-012", "📦", True, 0.500, 0.0200, 0.450, 0.0180])
        ws.append(["Euro Pallet", "PAL-001", "🪵", True, 25.000, 1.5000, 20.000, 1.4000])

        # 1. Dropdown for Column C (icon)
        icon_options = '"📦,🪵,🛢️,🛍️,🧺,🧊,🥛,🧀,🧈,🍦,🏷️"'
        icon_dv = DataValidation(type="list", formula1=icon_options, allow_blank=True)
        icon_dv.promptTitle = "Select Icon (Optional)"
        icon_dv.prompt = "Pick an emoji or leave blank to auto-detect from Name."
        ws.add_data_validation(icon_dv)
        icon_dv.add("C2:C500")

        # 2. Dropdown for Column D (is_container)
        bool_dv = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=False)
        ws.add_data_validation(bool_dv)
        bool_dv.add("D2:D500")

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = 'attachment; filename="item_types_template.xlsx"'
        wb.save(response)
        return response

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload_excel(self, request):
        """
        Parses an uploaded .xlsx file and creates/updates ItemTypes by SKU.
        Enforces all model clean() rules atomically.
        """
        excel_file = request.FILES.get('file')
        if not excel_file:
            return Response({"error": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)

        if not excel_file.name.endswith(('.xlsx', '.xlsm')):
            return Response({"error": "Please upload a valid .xlsx Excel file."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as exc:
            return Response({"error": f"Could not read Excel file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return Response({"error": "The Excel file is empty or missing data rows."}, status=status.HTTP_400_BAD_REQUEST)

        # Normalize headers (lowercase, stripped)
        headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
        required_cols = {"name", "sku", "is_container", "weight_kg", "volume_m3"}
        if not required_cols.issubset(set(headers)):
            return Response(
                {"error": f"Missing required columns: {', '.join(required_cols - set(headers))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        col_idx = {name: idx for idx, name in enumerate(headers)}

        def parse_bool(val):
            if isinstance(val, bool):
                return val
            return str(val).strip().lower() in ("true", "1", "yes", "да")

        def parse_decimal(val):
            if val is None or str(val).strip() == "":
                return None
            return Decimal(str(val).replace(",", ".").strip())

        created_count = 0
        updated_count = 0
        errors = []

        try:
            with transaction.atomic():
                for row_num, row in enumerate(rows[1:], start=2):
                    # Skip completely blank rows
                    if all(cell is None or str(cell).strip() == "" for cell in row):
                        continue
                    try:
                        name = str(row[col_idx["name"]]).strip()
                        sku = str(row[col_idx["sku"]]).strip()
                        is_container = parse_bool(row[col_idx["is_container"]])
                        icon_val = row[col_idx["icon"]] if "icon" in col_idx else None
                        icon = str(icon_val).strip() if icon_val else ("📦" if is_container else "🥛")

                        weight_kg = parse_decimal(row[col_idx["weight_kg"]])
                        volume_m3 = parse_decimal(row[col_idx["volume_m3"]])
                        max_load = parse_decimal(row[col_idx["max_load_weight_kg"]]) if "max_load_weight_kg" in col_idx else None
                        max_inner = parse_decimal(row[col_idx["max_inner_volume_m3"]]) if "max_inner_volume_m3" in col_idx else None

                        existing = ItemType.objects.filter(sku=sku).first()
                        if existing:
                            existing.name = name
                            existing.icon = icon
                            existing.is_container = is_container
                            existing.weight_kg = weight_kg
                            existing.volume_m3 = volume_m3
                            existing.max_load_weight_kg = max_load if is_container else None
                            existing.max_inner_volume_m3 = max_inner if is_container else None
                            existing.save()  # Triggers full_clean()
                            updated_count += 1
                        else:
                            item = ItemType(
                                name=name,
                                sku=sku,
                                icon=icon,
                                is_container=is_container,
                                weight_kg=weight_kg,
                                volume_m3=volume_m3,
                                max_load_weight_kg=max_load if is_container else None,
                                max_inner_volume_m3=max_inner if is_container else None,
                            )
                            item.save()  # Triggers full_clean()
                            created_count += 1

                    except (InvalidOperation, ValueError, TypeError) as exc:
                        errors.append(f"Row {row_num}: Invalid number format ({exc})")
                    except DjangoValidationError as exc:
                        msg = "; ".join(exc.messages)
                        errors.append(f"Row {row_num} ({sku}): {msg}")
            if errors:
                # Roll back all rows if any row failed validation
                raise ValueError("Validation failed")

        except ValueError as err:
            return Response({"error": errors}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
                "message": f"Import complete: {created_count} created, {updated_count} updated.",
                "created": created_count,
                "updated": updated_count,
            }, status=status.HTTP_200_OK )


class LocationViewSet(viewsets.ModelViewSet):
    queryset = Location.objects.all().order_by('id')
    serializer_class = LocationSerializer

    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Generates a sample .xlsx template for Locations with a LocationType dropdown."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Locations"

        headers = ["name", "location_type", "address"]
        ws.append(headers)

        # Sample rows matching your Belarus dairy supply chain
        ws.append(["Minsk Dairy Plant", "FACTORY", "st. Soltysa 185, Minsk, 220070, Belarus"])
        ws.append(["JSC Lidakhleboproduct", "WAREHOUSE", "st. Yanki Kupaly 132, Brest, 224000, Belarus"])
        ws.append(["Green City", "STORE", "st. Pritytskogo 156, Minsk, 220017, Belarus"])

        # Dropdown validation for Column B (location_type)
        type_dv = DataValidation(
            type="list",
            formula1='"FACTORY,WAREHOUSE,STORE"',
            allow_blank=False,
        )
        type_dv.promptTitle = "Location Type"
        type_dv.prompt = "Select FACTORY, WAREHOUSE, or STORE."
        ws.add_data_validation(type_dv)
        type_dv.add("B2:B500")

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = 'attachment; filename="locations_template.xlsx"'
        wb.save(response)
        return response

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload_excel(self, request):
        """
        Parses an uploaded .xlsx file and creates/updates Locations atomically.
        """
        excel_file = request.FILES.get('file')
        if not excel_file:
            return Response({"error": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)

        if not excel_file.name.endswith(('.xlsx', '.xlsm')):
            return Response({"error": "Please upload a valid .xlsx Excel file."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as exc:
            return Response({"error": f"Could not read Excel file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return Response({"error": "The Excel file is empty or missing data rows."},
                            status=status.HTTP_400_BAD_REQUEST)

        headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
        required_cols = {"name", "location_type", "address"}
        if not required_cols.issubset(set(headers)):
            return Response(
                {"error": f"Missing required columns: {', '.join(required_cols - set(headers))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        col_idx = {name: idx for idx, name in enumerate(headers)}
        valid_types = {choice[0] for choice in Location.LocationType.choices}

        # Allow friendly aliases in Excel too (e.g., "Regional Warehouse" -> "WAREHOUSE")
        type_aliases = {
            "FACTORY": "FACTORY",
            "ЗАВОД": "FACTORY",
            "WAREHOUSE": "WAREHOUSE",
            "REGIONAL WAREHOUSE": "WAREHOUSE",
            "СКЛАД": "WAREHOUSE",
            "РЕГИОНАЛЬНЫЙ СКЛАД": "WAREHOUSE",
            "STORE": "STORE",
            "МАГАЗИН": "STORE",
        }

        created_count = 0
        updated_count = 0
        errors = []

        try:
            with transaction.atomic():
                for row_num, row in enumerate(rows[1:], start=2):
                    if all(cell is None or str(cell).strip() == "" for cell in row):
                        continue

                    try:
                        name = str(row[col_idx["name"]] or "").strip()
                        raw_type = str(row[col_idx["location_type"]] or "").strip().upper()
                        address = str(row[col_idx["address"]] or "").strip()

                        if not name:
                            raise ValueError("Location name cannot be empty.")
                        if not address:
                            raise ValueError("Address cannot be empty.")

                        location_type = type_aliases.get(raw_type, raw_type)
                        if location_type not in valid_types:
                            raise ValueError(
                                f"Invalid location_type '{raw_type}'. Must be one of: {', '.join(valid_types)}."
                            )

                        existing = Location.objects.filter(
                            name__iexact=name, location_type=location_type
                        ).first()

                        if existing:
                            existing.name = name
                            existing.address = address
                            existing.full_clean()
                            existing.save()
                            updated_count += 1
                        else:
                            loc = Location(
                                name=name,
                                location_type=location_type,
                                address=address,
                            )
                            loc.full_clean()
                            loc.save()
                            created_count += 1

                    except (ValueError, TypeError) as exc:
                        errors.append(f"Row {row_num}: {exc}")
                    except DjangoValidationError as exc:
                        errors.append(f"Row {row_num}: {'; '.join(exc.messages)}")

                if errors:
                    raise ValueError("Validation failed")

        except ValueError:
            return Response({"error": errors}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "message": f"Locations import complete: {created_count} created, {updated_count} updated.",
                "created": created_count,
                "updated": updated_count,
            },
            status=status.HTTP_200_OK,
        )


class CargoUnitViewSet(viewsets.ModelViewSet):
    queryset = CargoUnit.objects.select_related('item_type', 'parent', 'current_location').all().order_by('id')
    serializer_class = CargoUnitSerializer

    @action(detail=True, methods=['post'])
    def pack(self, request, pk=None):
        """
        Custom action to pack this cargo unit into a target container (or unpack if parent_id is null).
        Payload: {"parent_id": 5}
        """
        unit = self.get_object()
        parent_id = request.data.get('parent_id')

        if parent_id is None:
            unit.parent = None
        else:
            try:
                unit.parent = CargoUnit.objects.get(pk=parent_id)
            except CargoUnit.DoesNotExist:
                return Response({"error": "Target container not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            unit.save()  # Triggers capacity validation
        except DjangoValidationError as exc:
            return Response({"error": exc.messages}, status=status.HTTP_400_BAD_REQUEST)

        return Response(self.get_serializer(unit).data)

    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """
        Generates an .xlsx template for Cargo Units.
        - When ?location_id= is provided on screen: omits location_name (5 columns).
        - When All Locations is active: includes location_name and destination_name (6 columns).
        """
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "CargoUnits"

        loc_id = request.query_params.get("location_id")
        selected_loc = (
            Location.objects.filter(pk=loc_id).first()
            if loc_id and loc_id.isdigit()
            else None
        )

        sample_pallet = ItemType.objects.filter(is_container=True).first()
        sample_product = ItemType.objects.filter(is_container=False).first()
        pallet_sku = sample_pallet.sku if sample_pallet else "PAL-001"
        product_sku = sample_product.sku if sample_product else "MILK-001"

        # Pick a sample destination (different from selected_loc if possible)
        sample_dest = (
            Location.objects.exclude(pk=selected_loc.pk).first()
            if selected_loc
            else Location.objects.last()
        )
        dest_name = sample_dest.name if sample_dest else "Green City"

        # Helper sheet for Excel dropdown lists (must be visible + single-quoted in formula1)
        ref_ws = wb.create_sheet(title="Lists")
        ref_ws.cell(row=1, column=1, value="Available SKUs")
        ref_ws.cell(row=1, column=2, value="Available Locations")

        skus = list(ItemType.objects.values_list("sku", flat=True).order_by("sku"))
        locs = list(Location.objects.values_list("name", flat=True).order_by("name"))

        for idx, sku in enumerate(skus, start=2):
            ref_ws.cell(row=idx, column=1, value=sku)
        for idx, name in enumerate(locs, start=2):
            ref_ws.cell(row=idx, column=2, value=name)

        if selected_loc:
            # 5 columns when origin location is already selected on screen
            headers = ["item_sku", "quantity", "destination_name", "barcode", "parent_barcode"]
            ws.append(headers)
            ws.append([pallet_sku, 1, dest_name, "SSCC-PAL-001", None])
            ws.append([product_sku, 10, dest_name, None, "SSCC-PAL-001"])

            if locs:
                dest_dv = DataValidation(
                    type="list",
                    formula1=f"='Lists'!$B$2:$B${len(locs) + 1}",
                    allow_blank=False,
                )
                ws.add_data_validation(dest_dv)
                dest_dv.add("C2:C500")
        else:
            # 6 columns when All Locations is active
            headers = ["item_sku", "quantity", "location_name", "destination_name", "barcode", "parent_barcode"]
            ws.append(headers)

            first_loc = Location.objects.first()
            loc_name = first_loc.name if first_loc else "Minsk Dairy Plant"
            ws.append([pallet_sku, 1, loc_name, dest_name, "SSCC-PAL-001", None])
            ws.append([product_sku, 10, loc_name, dest_name, None, "SSCC-PAL-001"])

            if locs:
                loc_dv = DataValidation(
                    type="list",
                    formula1=f"='Lists'!$B$2:$B${len(locs) + 1}",
                    allow_blank=True,
                )
                ws.add_data_validation(loc_dv)
                loc_dv.add("C2:C500")

                dest_dv = DataValidation(
                    type="list",
                    formula1=f"='Lists'!$B$2:$B${len(locs) + 1}",
                    allow_blank=False,
                )
                ws.add_data_validation(dest_dv)
                dest_dv.add("D2:D500")

        if skus:
            sku_dv = DataValidation(
                type="list",
                formula1=f"='Lists'!$A$2:$A${len(skus) + 1}",
                allow_blank=False,
            )
            ws.add_data_validation(sku_dv)
            sku_dv.add("A2:A500")

        # Auto-fit column widths so headers and values aren't truncated
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = max(max_len + 4, 16)

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        filename = (
            f"cargo_units_{selected_loc.name.lower().replace(' ', '_')}.xlsx"
            if selected_loc
            else "cargo_units_template.xlsx"
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        wb.save(response)
        return response

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload_excel(self, request):
        """
        Bulk-creates CargoUnits from Excel and resolves parent_barcode nesting atomically.
        - Requires: item_sku, quantity, destination_name.
        - Uses ?location_id= from the screen if provided (and validates consistency if location_name is also in the sheet).
        """
        excel_file = request.FILES.get('file')
        if not excel_file:
            return Response({"error": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)

        if not excel_file.name.endswith(('.xlsx', '.xlsm')):
            return Response({"error": "Please upload a valid .xlsx Excel file."}, status=status.HTTP_400_BAD_REQUEST)

        # Resolve active screen location if passed via ?location_id=
        loc_id = request.query_params.get("location_id")
        active_location = (
            Location.objects.filter(pk=loc_id).first()
            if loc_id and loc_id.isdigit()
            else None
        )

        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as exc:
            return Response({"error": f"Could not read Excel file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return Response({"error": "The Excel file is empty or missing data rows."}, status=status.HTTP_400_BAD_REQUEST)

        headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
        required_cols = {"item_sku", "quantity", "destination_name"}
        if not required_cols.issubset(set(headers)):
            return Response(
                {"error": f"Missing required columns: {', '.join(required_cols - set(headers))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        col_idx = {name: idx for idx, name in enumerate(headers)}
        sku_map = {it.sku.lower(): it for it in ItemType.objects.all()}
        loc_map = {loc.name.lower(): loc for loc in Location.objects.all()}

        created_count = 0
        errors = []
        pending_links = []  # (row_num, child_unit, parent_barcode)

        try:
            with transaction.atomic():
                # Pass 1: Create all CargoUnits without parent links first
                for row_num, row in enumerate(rows[1:], start=2):
                    if all(cell is None or str(cell).strip() == "" for cell in row):
                        continue

                    try:
                        # 1. Item Type by SKU
                        sku = str(row[col_idx["item_sku"]] or "").strip()
                        if not sku:
                            raise ValueError("item_sku cannot be empty.")

                        item_type = sku_map.get(sku.lower())
                        if not item_type:
                            raise ValueError(f"Unknown SKU '{sku}'. Create it in Item Types first.")

                        # 2. Quantity (containers are enforced to quantity == 1)
                        qty_raw = row[col_idx["quantity"]]
                        quantity = int(qty_raw) if qty_raw is not None else 1
                        if quantity < 1:
                            raise ValueError("quantity must be at least 1.")
                        if item_type.is_container and quantity != 1:
                            raise ValueError(f"Container '{item_type.name}' must have quantity = 1 (got {quantity}).")

                        # 3. Current Location (defaults to screen's active_location if column omitted/blank)
                        current_location = active_location
                        if "location_name" in col_idx and row[col_idx["location_name"]]:
                            loc_str = str(row[col_idx["location_name"]]).strip()
                            parsed_loc = loc_map.get(loc_str.lower())
                            if not parsed_loc:
                                raise ValueError(f"Unknown location '{loc_str}'.")
                            if active_location and parsed_loc != active_location:
                                raise ValueError(
                                    f"Row location '{parsed_loc.name}' does not match active facility '{active_location.name}'."
                                )
                            current_location = parsed_loc

                        # 4. Required Destination
                        dest_str = str(row[col_idx["destination_name"]] or "").strip()
                        if not dest_str:
                            raise ValueError("destination_name is required.")
                        destination = loc_map.get(dest_str.lower())
                        if not destination:
                            raise ValueError(f"Unknown destination '{dest_str}'.")

                        # 5. Optional Barcodes
                        barcode = (
                            str(row[col_idx["barcode"]]).strip()
                            if "barcode" in col_idx and row[col_idx["barcode"]]
                            else None
                        )
                        parent_barcode = (
                            str(row[col_idx["parent_barcode"]]).strip()
                            if "parent_barcode" in col_idx and row[col_idx["parent_barcode"]]
                            else None
                        )

                        unit = CargoUnit(
                            item_type=item_type,
                            quantity=quantity,
                            current_location=current_location,
                            destination=destination,
                            barcode=barcode,
                        )
                        unit.save()  # Triggers full_clean()
                        created_count += 1

                        if parent_barcode:
                            pending_links.append((row_num, unit, parent_barcode))

                    except (ValueError, TypeError) as exc:
                        errors.append(f"Row {row_num}: {exc}")
                    except DjangoValidationError as exc:
                        errors.append(f"Row {row_num}: {'; '.join(exc.messages)}")

                # Pass 2: Nest children inside parent containers by barcode (triggers capacity, location & destination checks)
                for row_num, unit, parent_bc in pending_links:
                    try:
                        parent_unit = CargoUnit.objects.filter(barcode__iexact=parent_bc).first()
                        if not parent_unit:
                            raise ValueError(f"Parent container with barcode '{parent_bc}' not found.")
                        unit.parent = parent_unit
                        unit.save()
                    except (ValueError, DjangoValidationError) as exc:
                        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
                        errors.append(f"Row {row_num} (packing into '{parent_bc}'): {msg}")

                if errors:
                    raise ValueError("Validation failed")

        except ValueError:
            return Response({"error": errors}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "message": f"Cargo import complete: {created_count} units created.",
                "created": created_count,
            },
            status=status.HTTP_200_OK,
        )


class TruckViewSet(viewsets.ModelViewSet):
    queryset = Truck.objects.all().order_by('id')
    serializer_class = TruckSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Generates a sample .xlsx template for Fleet Trucks."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Trucks"

        headers = [
            "license_plate",
            "model_name",
            "max_weight_kg",
            "max_volume_m3",
        ]
        ws.append(headers)

        # Sample rows (heavy semi-trailer, regional refrigerated truck, urban delivery van)
        ws.append(["4582 IK-7", "MAZ-5440 (20t Reefer)", 20000.00, 82.00])
        ws.append(["7104 AM-7", "Volvo FH460 Cold-Chain", 22000.00, 86.00])
        ws.append(["3319 BK-7", "MAZ-4371 Cornflower (5t)", 5000.00, 32.00])
        ws.append(["9081 EP-7", "Mercedes-Benz Atego 1224", 6500.00, 40.00])
        ws.append(["1845 MH-7", "GAZelle Next Fridge Van", 1500.00, 12.50])

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = 'attachment; filename="trucks_template.xlsx"'
        wb.save(response)
        return response

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload_excel(self, request):
        """
        Parses an uploaded .xlsx file and creates/updates Fleet Trucks by license_plate atomically.
        """
        excel_file = request.FILES.get('file')
        if not excel_file:
            return Response({"error": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)

        if not excel_file.name.endswith(('.xlsx', '.xlsm')):
            return Response({"error": "Please upload a valid .xlsx Excel file."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as exc:
            return Response({"error": f"Could not read Excel file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return Response({"error": "The Excel file is empty or missing data rows."}, status=status.HTTP_400_BAD_REQUEST)

        headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
        required_cols = {"license_plate", "model_name", "max_weight_kg", "max_volume_m3"}
        if not required_cols.issubset(set(headers)):
            return Response(
                {"error": f"Missing required columns: {', '.join(required_cols - set(headers))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        col_idx = {name: idx for idx, name in enumerate(headers)}

        def parse_decimal(val, field_label):
            if val is None or str(val).strip() == "":
                raise ValueError(f"{field_label} cannot be empty.")
            num = Decimal(str(val).replace(",", ".").strip())
            if num <= 0:
                raise ValueError(f"{field_label} must be greater than 0.")
            return num

        created_count = 0
        updated_count = 0
        errors = []

        try:
            with transaction.atomic():
                for row_num, row in enumerate(rows[1:], start=2):
                    if all(cell is None or str(cell).strip() == "" for cell in row):
                        continue

                    try:
                        license_plate = str(row[col_idx["license_plate"]] or "").strip().upper()
                        model_name = str(row[col_idx["model_name"]] or "").strip()

                        if not license_plate:
                            raise ValueError("License plate cannot be empty.")
                        if not model_name:
                            raise ValueError("Model name cannot be empty.")

                        max_weight = parse_decimal(row[col_idx["max_weight_kg"]], "max_weight_kg")
                        max_volume = parse_decimal(row[col_idx["max_volume_m3"]], "max_volume_m3")

                        existing = Truck.objects.filter(license_plate__iexact=license_plate).first()
                        if existing:
                            existing.license_plate = license_plate
                            existing.model_name = model_name
                            existing.max_weight_kg = max_weight
                            existing.max_volume_m3 = max_volume
                            existing.full_clean()
                            existing.save()
                            updated_count += 1
                        else:
                            truck = Truck(
                                license_plate=license_plate,
                                model_name=model_name,
                                max_weight_kg=max_weight,
                                max_volume_m3=max_volume,
                            )
                            truck.full_clean()
                            truck.save()
                            created_count += 1

                    except (InvalidOperation, ValueError, TypeError) as exc:
                        errors.append(f"Row {row_num}: {exc}")
                    except DjangoValidationError as exc:
                        errors.append(f"Row {row_num}: {'; '.join(exc.messages)}")

                if errors:
                    raise ValueError("Validation failed")

        except ValueError:
            return Response({"error": errors}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "message": f"Fleet import complete: {created_count} created, {updated_count} updated.",
                "created": created_count,
                "updated": updated_count,
            },
            status=status.HTTP_200_OK,
        )


class ShipmentViewSet(viewsets.ModelViewSet):
    queryset = Shipment.objects.select_related('truck', 'origin', 'destination').prefetch_related('cargo_units').all().order_by('id')
    serializer_class = ShipmentSerializer

    @action(detail=True, methods=['post'])
    def mark_delivered(self, request, pk=None):
        """
        Marks the shipment as DELIVERED and recursively updates the current_location
        of all loaded cargo and their nested contents.
        """
        shipment = self.get_object()
        shipment.status = Shipment.Status.DELIVERED
        shipment.arrival_time = timezone.now()
        shipment.save()

        for unit in shipment.cargo_units.all():
            unit.update_location_recursively(shipment.destination)

        return Response(self.get_serializer(shipment).data)

    @action(detail=True, methods=['get'])
    def mci(self, request, pk=None):
        """
        Returns all MCI CargoUnits for this truck.
        """
        shipment = self.get_object()
        mci_units = shipment.get_mci_items()
        serializer = CargoUnitSerializer(mci_units, many=True)

        return Response(serializer.data)

