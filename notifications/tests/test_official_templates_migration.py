import importlib

import pytest
from django.apps import apps

from notifications.models import NotificationTemplate, NotificationType

migration = importlib.import_module('notifications.migrations.0021_remove_personal_data_from_official_templates')


def _create(type, language, body, html_body=''):
    template = NotificationTemplate.objects.language(language).create(
        type=type, is_default_template=True, subject='subject', body=body, html_body=html_body,
    )
    return template


@pytest.mark.django_db
def test_migration_replaces_only_templates_with_personal_data():
    official = NotificationType.RESERVATION_CREATED_OFFICIAL
    leaking = _create(
        official, 'fi',
        'Tila: {{ resource }}\nVaraaja: {{ reserver_name }}\n{% if comments is defined and comments %}\n{{ comments }}\n{% endif %}\nAika: {{ begin }}\n',
        '<div><p style="x">Tila: {{ resource }}</p><p style="x">Email: {{ reserver_email_address }}</p>'
        '{% if reserver_phone_number %}<p>{{ reserver_phone_number }}</p>{% else %}<p>--</p>{% endif %}</div>',
    )
    clean = _create(NotificationType.RESERVATION_MODIFIED_OFFICIAL, 'en', 'Customer edited {{ resource }}')
    reserver_facing = _create(NotificationType.RESERVATION_CREATED, 'fi', 'Hei {{ reserver_name }}')

    migration.remove_personal_data(apps, None)

    leaking.set_current_language('fi')
    leaking.refresh_from_db()
    assert 'Siirry Varaamoon käsittelemään varaus.' in leaking.body
    assert 'Siirry Varaamoon käsittelemään varaus.' in leaking.html_body
    assert 'reserver_' not in leaking.body + leaking.html_body
    assert 'comments' not in leaking.body
    # the rest of the customer's template is preserved
    assert 'Tila: {{ resource }}' in leaking.body and 'Aika: {{ begin }}' in leaking.body
    assert leaking.html_body.startswith('<div><p style="x">Tila: {{ resource }}</p><p style="x">Siirry')
    assert '--' not in leaking.html_body

    clean.refresh_from_db()
    assert clean.safe_translation_getter('body', language_code='en') == 'Customer edited {{ resource }}'
    reserver_facing.refresh_from_db()
    assert reserver_facing.safe_translation_getter('body', language_code='fi') == 'Hei {{ reserver_name }}'
