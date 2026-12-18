from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cases", "0007_dec9_meetings_help_reminders"),
    ]

    operations = [
        migrations.AddField(
            model_name="message",
            name="replies_to",
            field=models.ManyToManyField(blank=True, related_name="replies", to="cases.helprequest"),
        ),
    ]
