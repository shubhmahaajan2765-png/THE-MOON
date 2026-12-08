from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0015_clear_user_copied_profile_card_consequences'),
    ]

    operations = [
        migrations.AddField(
            model_name='storymemory',
            name='caption',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='storymemory',
            name='music_artist',
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name='storymemory',
            name='music_title',
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name='storymemory',
            name='music_url',
            field=models.URLField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='storymemory',
            name='original_post',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='core.userpost'),
        ),
    ]
