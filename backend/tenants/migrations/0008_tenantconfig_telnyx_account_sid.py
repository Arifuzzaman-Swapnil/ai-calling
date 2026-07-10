from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0007_tenantconfig_vad_silence_ms'),
    ]

    operations = [
        migrations.AddField(
            model_name='tenantconfig',
            name='telnyx_account_sid',
            field=models.CharField(blank=True, max_length=64),
        ),
    ]
