from django.db import migrations

# Starting list. Admins can rename, reorder, hide, add or delete these in the admin at any time.
CATEGORIES = [
    ("Repairs and maintenance", "Plumbing, electrical, painting, general repairs"),
    ("Security", "Guards, CCTV, access control"),
    ("Diesel", "Diesel for the generator"),
    ("Generator servicing", "Servicing and parts for generators"),
    ("Water", "Borehole, tanker supply, treatment"),
    ("Cleaning", "Cleaning and sanitation"),
    ("LAWMA", "Lagos waste management charges"),
    ("Estate dues", "Estate and service charges paid by the owner"),
    ("Insurance", "Building and contents insurance"),
    ("Taxes and levies", "Land use charge, tenement rates, other levies"),
    ("Management fee", "Property management fees"),
    ("Other", "Anything that fits nowhere else"),
]


def seed(apps, schema_editor):
    ExpenseCategory = apps.get_model("expenses", "ExpenseCategory")
    for position, (name, description) in enumerate(CATEGORIES, start=1):
        ExpenseCategory.objects.get_or_create(
            name=name, defaults={"description": description, "sort_order": position * 10}
        )


class Migration(migrations.Migration):
    dependencies = [("expenses", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
