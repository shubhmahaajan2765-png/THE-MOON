from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0017_gallery_save_permission'),
    ]

    operations = [
        migrations.AlterField(
            model_name='userpost',
            name='allow_gallery_save',
            field=models.BooleanField(default=True),
        ),
        migrations.AlterField(
            model_name='story',
            name='allow_gallery_save',
            field=models.BooleanField(default=True),
        ),
    ]
