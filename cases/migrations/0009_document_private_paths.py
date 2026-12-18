import cases.paths
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cases", "0008_message_replies_to"),
    ]

    operations = [
        migrations.AlterField(
            model_name="document",
            name="file",
            field=models.FileField(upload_to=cases.paths.document_upload_path),
        ),
    ]
