from django.db import migrations


def clear_copied_reasons(apps, schema_editor):
    ProfileCard = apps.get_model('core', 'ProfileCard')
    for card in ProfileCard.objects.all():
        if card.consequences and card.consequences == card.reason:
            card.consequences = ''
            card.save(update_fields=['consequences'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0014_profilecard_consequences'),
    ]

    operations = [
        migrations.RunPython(clear_copied_reasons, migrations.RunPython.noop),
    ]
