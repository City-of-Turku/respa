import re

from django.db import migrations

OFFICIAL_TYPES = (
    'reservation_requested_official',
    'reservation_created_official',
    'reservation_created_with_access_code_official',
    'reservation_modified_official',
    'reservation_cancelled_official',
)

ACTION_TEXT = {
    'fi': 'Siirry Varaamoon käsittelemään varaus.',
    'sv': 'Gå till Varaamo för att behandla bokningen.',
    'en': 'Go to Varaamo to process the reservation.',
}

PERSONAL_VAR = r'(?:reserver_\w+|billing_\w+|comments|staff_name)'

# {% if <personal var> ... %} ... [{% else %} ...] {% endif %} without nested ifs
CONDITIONAL_BLOCK = (
    r'\{%-?\s*if\s+' + PERSONAL_VAR + r'\b[^%]*%\}'
    r'(?:(?!\{%-?\s*if\b).)*?\{%-?\s*endif\s*-?%\}'
)
HTML_PERSONAL_PARAGRAPH = (
    r'<p\b[^>]*>(?:(?!</p>).)*?\{\{\s*' + PERSONAL_VAR + r'\s*\}\}(?:(?!</p>).)*?</p>'
)
TEXT_PERSONAL_LINE = r'^[^\n]*\{\{\s*' + PERSONAL_VAR + r'\s*\}\}[^\n]*\n?'

TEXT_PATTERN = re.compile(f'{CONDITIONAL_BLOCK}|{TEXT_PERSONAL_LINE}', re.DOTALL | re.MULTILINE)
HTML_PATTERN = re.compile(f'{CONDITIONAL_BLOCK}|{HTML_PERSONAL_PARAGRAPH}', re.DOTALL)
PERSONAL_PLACEHOLDER = re.compile(r'\{[{%]-?[^}]*\b' + PERSONAL_VAR + r'\b[^}]*[}%]\}')


def _replace_first(pattern, text, replacement):
    """Remove every personal-data match; the first one is replaced by the Varaamo instruction."""
    state = {'first': True}

    def repl(match):
        if state['first']:
            state['first'] = False
            return replacement(match.group(0))
        return ''

    return pattern.sub(repl, text)


def clean_text_body(body, language):
    action = ACTION_TEXT[language] + '\n{% if varaamo_url %}{{ varaamo_url }}{% endif %}\n'
    return _replace_first(TEXT_PATTERN, body, lambda _: action)


def clean_html_body(html_body, language):
    def build(matched):
        # Reuse the styling of the removed paragraph when there is one.
        opening_tag = re.match(r'<p\b[^>]*>', matched)
        return (
            f'{opening_tag.group(0) if opening_tag else "<p>"}{ACTION_TEXT[language]}'
            '{% if varaamo_url %}<br><a href="{{ varaamo_url }}">{{ varaamo_url }}</a>{% endif %}</p>'
        )

    return _replace_first(HTML_PATTERN, html_body, build)


def remove_personal_data(apps, schema_editor):
    Translation = apps.get_model('notifications', 'NotificationTemplateTranslation')
    translations = Translation.objects.filter(
        master__type__in=OFFICIAL_TYPES,
        language_code__in=ACTION_TEXT.keys(),
    )
    for translation in translations:
        updated_fields = []
        if PERSONAL_PLACEHOLDER.search(translation.body or ''):
            translation.body = clean_text_body(translation.body, translation.language_code)
            updated_fields.append('body')
        if PERSONAL_PLACEHOLDER.search(translation.html_body or ''):
            translation.html_body = clean_html_body(translation.html_body, translation.language_code)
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
