import re

from django.db import migrations

OFFICIAL_TYPES = {
    'reservation_requested_official': {
        'fi': 'Uusi alustava varaus on tehty.',
        'sv': 'En ny preliminär bokning har gjorts.',
        'en': 'A new preliminary reservation has been made.',
    },
    'reservation_created_official': {
        'fi': 'Uusi varaus on tehty.',
        'sv': 'En ny bokning har gjorts.',
        'en': 'A new reservation has been made.',
    },
    'reservation_created_with_access_code_official': {
        'fi': 'Uusi varaus on tehty.',
        'sv': 'En ny bokning har gjorts.',
        'en': 'A new reservation has been made.',
    },
    'reservation_modified_official': {
        'fi': 'Varausta on muokattu.',
        'sv': 'En bokning har ändrats.',
        'en': 'A reservation has been modified.',
    },
    'reservation_cancelled_official': {
        'fi': 'Varaus on peruttu.',
        'sv': 'En bokning har avbokats.',
        'en': 'A reservation has been cancelled.',
    },
}

LABELS = {
    'fi': ('Tila', 'Toimipiste', 'Alkaa', 'Loppuu', 'Siirry Varaamoon käsittelemään varaus.'),
    'sv': ('Lokal', 'Enhet', 'Börjar', 'Slutar', 'Gå till Varaamo för att behandla bokningen.'),
    'en': ('Resource', 'Unit', 'Starts', 'Ends', 'Go to Varaamo to process the reservation.'),
}

PERSONAL_DATA_PLACEHOLDER = re.compile(
    r'\{[{%][^}]*\b(reserver_\w*|billing_\w*|comments|staff_name)\b[^}]*[}%]\}'
)


def build_body(intro, language):
    resource, unit, begin, end, action = LABELS[language]
    return (
        f'{intro}\n\n'
        f'{resource}: {{{{ resource }}}}\n'
        f'{unit}: {{{{ unit }}}}\n'
        f'{begin}: {{{{ begin }}}}\n'
        f'{end}: {{{{ end }}}}\n\n'
        f'{action}\n'
        '{% if varaamo_url %}{{ varaamo_url }}{% endif %}\n'
    )


def build_html_body(intro, language):
    resource, unit, begin, end, action = LABELS[language]
    return (
        f'<p>{intro}</p>\n'
        f'<p>{resource}: {{{{ resource }}}}<br>\n'
        f'{unit}: {{{{ unit }}}}<br>\n'
        f'{begin}: {{{{ begin }}}}<br>\n'
        f'{end}: {{{{ end }}}}</p>\n'
        f'<p>{action}\n'
        '{% if varaamo_url %}<br><a href="{{ varaamo_url }}">{{ varaamo_url }}</a>{% endif %}</p>\n'
    )


def remove_personal_data(apps, schema_editor):
    Translation = apps.get_model('notifications', 'NotificationTemplateTranslation')
    translations = Translation.objects.filter(
        master__type__in=OFFICIAL_TYPES.keys(),
        language_code__in=LABELS.keys(),
    ).select_related('master')
    for translation in translations:
        intro = OFFICIAL_TYPES[translation.master.type][translation.language_code]
        updated_fields = []
        if PERSONAL_DATA_PLACEHOLDER.search(translation.body or ''):
            translation.body = build_body(intro, translation.language_code)
            updated_fields.append('body')
        if PERSONAL_DATA_PLACEHOLDER.search(translation.html_body or ''):
            translation.html_body = build_html_body(intro, translation.language_code)
            updated_fields.append('html_body')
        if updated_fields:
            translation.save(update_fields=updated_fields)


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0020_missing_migrations'),
    ]

    operations = [
        migrations.RunPython(remove_personal_data, migrations.RunPython.noop),
    ]
