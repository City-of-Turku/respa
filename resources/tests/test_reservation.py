import datetime
import pytest

import arrow
from django.core.exceptions import ValidationError
from django.utils.translation import activate
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from freezegun import freeze_time

from notifications.models import NotificationTemplate, NotificationType
from resources.enums import UnitAuthorizationLevel
from resources.models.utils import build_reservations_ical_file
from resources.models import (
    Day,
    Period,
    Reservation,
    ReservationMetadataSet,
    Resource,
    ResourceType,
    Unit,
    UnitAuthorization,
    ReservationHomeMunicipalityField,
    ReservationHomeMunicipalitySet,
)


class ReservationTestCase(TestCase):

    def setUp(self):
        u1 = Unit.objects.create(name='Unit 1', id='unit_1', time_zone='Europe/Helsinki')
        u2 = Unit.objects.create(name='Unit 2', id='unit_2', time_zone='Europe/Helsinki')
        rt = ResourceType.objects.create(name='Type 1', id='type_1', main_type='space')
        Resource.objects.create(name='Resource 1a', id='r1a', unit=u1, type=rt)
        Resource.objects.create(name='Resource 1b', id='r1b', unit=u1, type=rt)
        Resource.objects.create(name='Resource 2a', id='r2a', unit=u2, type=rt)
        Resource.objects.create(name='Resource 2b', id='r2b', unit=u2, type=rt)

        p1 = Period.objects.create(start='2116-06-01', end='2116-09-01', unit=u1, name='')
        p2 = Period.objects.create(start='2116-06-01', end='2116-09-01', unit=u2, name='')
        p3 = Period.objects.create(start='2116-06-01', end='2116-09-01', resource_id='r1a', name='')
        Day.objects.create(period=p1, weekday=0, opens='08:00', closes='22:00')
        Day.objects.create(period=p2, weekday=1, opens='08:00', closes='16:00')
        Day.objects.create(period=p3, weekday=0, opens='08:00', closes='18:00')

        u1.update_opening_hours()
        u2.update_opening_hours()

    def test_opening_hours(self):
        r1a = Resource.objects.get(id='r1a')
        r1b = Resource.objects.get(id='r1b')

        date = arrow.get('2116-06-01').date()
        end = arrow.get('2116-06-02').date()
        days = r1a.get_opening_hours(begin=date, end=end)  # Monday
        hours = days[date][0]  # first day object of chosen days
        self.assertEqual(hours['opens'].time(), datetime.time(8, 00))
        self.assertEqual(hours['closes'].time(), datetime.time(18, 00))

        days = r1b.get_opening_hours(begin=date, end=end)  # Monday
        hours = days[date][0]  # first day object of chosen days
        self.assertEqual(hours['opens'].time(), datetime.time(8, 00))
        self.assertEqual(hours['closes'].time(), datetime.time(22, 00))

    def test_reservation(self):
        r1a = Resource.objects.get(id='r1a')
        r1b = Resource.objects.get(id='r1b')

        tz = timezone.get_current_timezone()
        begin = tz.localize(datetime.datetime(2116, 6, 1, 8, 0, 0))
        end = begin + datetime.timedelta(hours=2)

        reservation = Reservation.objects.create(resource=r1a, begin=begin, end=end)
        reservation.clean()

        # Attempt overlapping reservation
        with self.assertRaises(ValidationError):
            reservation = Reservation(resource=r1a, begin=begin, end=end)
            reservation.clean()

        valid_begin = begin + datetime.timedelta(hours=3)
        valid_end = end + datetime.timedelta(hours=3)

        # Attempt incorrectly aligned begin time
        with self.assertRaises(ValidationError):
            reservation = Reservation(resource=r1a, begin=valid_begin + datetime.timedelta(minutes=1), end=valid_end)
            reservation.clean()

        # Attempt incorrectly aligned end time
        with self.assertRaises(ValidationError):
            reservation = Reservation(resource=r1a, begin=valid_begin, end=valid_end + datetime.timedelta(minutes=1))
            reservation.clean()

        # Attempt reservation that starts before the resource opens
        # Should not raise an exception as this check isn't included in model clean
        reservation = Reservation(
            resource=r1a,
            begin=begin - datetime.timedelta(hours=1),
            end=begin
        )
        reservation.clean()

        begin = tz.localize(datetime.datetime(2116, 6, 1, 16, 0, 0))
        end = begin + datetime.timedelta(hours=2)

        # Make a reservation that ends when the resource closes
        reservation = Reservation(resource=r1a, begin=begin, end=end)
        reservation.clean()

        # Attempt reservation that ends after the resource closes
        # Should not raise an exception as this check isn't included in model clean
        reservation = Reservation(resource=r1a, begin=begin, end=end + datetime.timedelta(hours=1))
        reservation.clean()


@pytest.mark.django_db
def test_need_manual_confirmation_metadata_set(resource_in_unit):
    data_set = ReservationMetadataSet.objects.get(name='default')
    assert data_set.supported_fields.exists()
    assert data_set.required_fields.exists()


@freeze_time('2115-04-02')
@pytest.mark.django_db
def test_valid_reservation_duration_with_slot_size(resource_with_opening_hours):
    resource_with_opening_hours.min_period = datetime.timedelta(hours=1)
    resource_with_opening_hours.slot_size = datetime.timedelta(minutes=30)
    resource_with_opening_hours.save()

    tz = timezone.get_current_timezone()
    begin = tz.localize(datetime.datetime(2115, 6, 1, 8, 0, 0))
    end = begin + datetime.timedelta(hours=2, minutes=30)

    reservation = Reservation(resource=resource_with_opening_hours, begin=begin, end=end)
    reservation.clean()


@freeze_time('2115-04-02')
@pytest.mark.django_db
def test_invalid_reservation_duration_with_slot_size(resource_with_opening_hours):
    activate('en')

    resource_with_opening_hours.min_period = datetime.timedelta(hours=1)
    resource_with_opening_hours.slot_size = datetime.timedelta(minutes=30)
    resource_with_opening_hours.save()

    tz = timezone.get_current_timezone()
    begin = tz.localize(datetime.datetime(2115, 6, 1, 8, 0, 0))
    end = begin + datetime.timedelta(hours=2, minutes=45)

    reservation = Reservation(resource=resource_with_opening_hours, begin=begin, end=end)

    with pytest.raises(ValidationError) as error:
        reservation.clean()
    assert error.value.code == 'invalid_time_slot'


@freeze_time('2115-04-02')
@pytest.mark.django_db
def test_admin_may_bypass_min_period(resource_with_opening_hours, user):
    """
    Admin users should be able to bypass min_period,
    and their minimum reservation time should be limited by slot_size
    """
    activate('en')

    # min_period is bypassed respecting slot_size restriction
    resource_with_opening_hours.min_period = datetime.timedelta(hours=1)
    resource_with_opening_hours.slot_size = datetime.timedelta(minutes=30)
    resource_with_opening_hours.save()

    tz = timezone.get_current_timezone()
    begin = tz.localize(datetime.datetime(2115, 6, 1, 8, 0, 0))
    end = begin + datetime.timedelta(hours=0, minutes=30)

    UnitAuthorization.objects.create(
        subject=resource_with_opening_hours.unit,
        level=UnitAuthorizationLevel.admin,
        authorized=user,
    )

    reservation = Reservation(resource=resource_with_opening_hours, begin=begin, end=end, user=user)
    reservation.clean()

    # min_period is bypassed and slot_size restriction is violated
    resource_with_opening_hours.slot_size = datetime.timedelta(minutes=25)
    resource_with_opening_hours.save()

    with pytest.raises(ValidationError) as error:
        reservation.clean()
    assert error.value.code == 'invalid_time_slot'

@pytest.mark.django_db
def test_reservation_home_municipality_field_str():
    home_municipality_field = ReservationHomeMunicipalityField.objects.create(name='test municipality')
    assert str(home_municipality_field) == 'test municipality'

@pytest.mark.django_db
def test_reservation_home_municipality_set_str():
    home_municipality_set = ReservationHomeMunicipalitySet.objects.create(name='test municipality set')
    assert str(home_municipality_set) == 'test municipality set'



@pytest.mark.parametrize('virtual_address', (
    None,
    'jokin://linkki/jonnekkin'
))
@pytest.mark.django_db
def test_reservation_notification_template_takes_place_virtually(resource_in_unit, virtual_address):

    tz = timezone.get_current_timezone()
    begin = tz.localize(datetime.datetime(2115, 6, 1, 8, 0, 0))
    end = begin + datetime.timedelta(hours=0, minutes=30)

    reservation = Reservation(
        resource=resource_in_unit,
        takes_place_virtually=True,
        virtual_address=virtual_address,
        begin=begin,
        end=end
    )
    context = reservation.get_notification_context('fi')
    assert 'takes_place_virtually' in context
    if virtual_address:
        assert 'virtual_address' in context
    else:
        assert 'virtual_address' not in context


STAFF_PERSONAL_DATA_KEYS = (
    'reserver_name', 'reserver_email_address', 'reserver_phone_number',
    'reserver_address_street', 'reserver_address_zip', 'reserver_address_city',
    'billing_first_name', 'billing_last_name', 'billing_email_address',
    'billing_phone_number', 'billing_address_street', 'billing_address_zip',
    'billing_address_city', 'comments', 'staff_name',
)


def _personal_reservation(resource, user):
    tz = timezone.get_current_timezone()
    begin = tz.localize(datetime.datetime(2115, 6, 1, 8, 0, 0))
    return Reservation.objects.create(
        resource=resource, user=user, begin=begin, end=begin + datetime.timedelta(hours=1),
        reserver_name='Secret Reserver', reserver_email_address='secret@example.com',
        reserver_phone_number='0401234567', billing_first_name='Bill', billing_email_address='bill@example.com',
        comments='private comment',
    )


@override_settings(VARAAMO_URL='https://varaamo.example.com')
@pytest.mark.parametrize('notification_type', (
    NotificationType.RESERVATION_REQUESTED_OFFICIAL,
    NotificationType.RESERVATION_CREATED_OFFICIAL,
    NotificationType.RESERVATION_CREATED_WITH_ACCESS_CODE_OFFICIAL,
    NotificationType.RESERVATION_MODIFIED_OFFICIAL,
    NotificationType.RESERVATION_CANCELLED_OFFICIAL,
))
@pytest.mark.django_db
def test_staff_notification_context_has_no_personal_data(resource_in_unit, user, notification_type):
    user.is_staff = True
    reservation = _personal_reservation(resource_in_unit, user)

    context = reservation.get_notification_context('fi', notification_type=notification_type)

    for key in STAFF_PERSONAL_DATA_KEYS:
        assert key not in context
    assert context['resource'] == resource_in_unit.name
    assert context['unit'] == resource_in_unit.unit.name
    assert 'begin' in context and 'end' in context
    assert context['varaamo_url'] == 'https://varaamo.example.com'


@pytest.mark.parametrize('notification_type', (
    NotificationType.RESERVATION_CREATED,
    NotificationType.RESERVATION_REQUESTED,
    NotificationType.RESERVATION_CREATED_BY_OFFICIAL,
))
@pytest.mark.django_db
def test_reserver_notification_context_keeps_personal_data(resource_in_unit, user, notification_type):
    reservation = _personal_reservation(resource_in_unit, user)

    context = reservation.get_notification_context('fi', notification_type=notification_type)

    assert context['reserver_name'] == 'Secret Reserver'
    assert context['reserver_email_address'] == 'secret@example.com'
    assert context['reserver_phone_number'] == '0401234567'
    assert context['billing_first_name'] == 'Bill'
    assert 'varaamo_url' not in context


@pytest.mark.django_db
def test_ical_file_personal_data_only_for_reserver(resource_in_unit, user):
    reservation = _personal_reservation(resource_in_unit, user)

    staff_ics = build_reservations_ical_file([reservation], include_reserver=False).decode()
    reserver_ics = build_reservations_ical_file([reservation]).decode()

    for value in ('Secret Reserver', 'secret@example.com', '0401234567', 'ATTENDEE'):
        assert value not in staff_ics
    assert 'secret@example.com' in reserver_ics
    assert 'Secret Reserver' in reserver_ics


@override_settings(RESPA_MAILS_ENABLED=True)
@pytest.mark.django_db
def test_notify_staff_about_reservation_ics_has_no_personal_data(resource_in_unit, user):
    resource_in_unit.resource_staff_emails = ['staff@turku.fi']
    resource_in_unit.save()
    NotificationTemplate.objects.language('fi').create(
        type=NotificationType.RESERVATION_CREATED_OFFICIAL, is_default_template=True,
        short_message='short', subject='subject', body='Go to Varaamo.',
    )
    reservation = _personal_reservation(resource_in_unit, user)

    reservation.notify_staff_about_reservation(NotificationType.RESERVATION_CREATED_OFFICIAL)

    assert len(mail.outbox) == 1
    _, ics, _ = mail.outbox[0].attachments[0]
    ics = ics.decode() if isinstance(ics, bytes) else ics
    assert 'UID:respa_reservation_' in ics
    assert 'secret@example.com' not in ics
    assert 'Secret Reserver' not in ics
    assert 'secret@example.com' not in mail.outbox[0].body


def test_get_non_turku_emails():
    from resources.models.utils import get_non_turku_emails
    emails = ['a@turku.fi', 'B@TURKU.FI', 'c@gmail.com', 'd@turku.fi.example.com', 'e@sub.turku.fi']
    assert get_non_turku_emails(emails) == ['c@gmail.com', 'd@turku.fi.example.com', 'e@sub.turku.fi']
    assert get_non_turku_emails(None) == []


@override_settings(RESPA_MAILS_ENABLED=True)
@pytest.mark.django_db
def test_notify_staff_warns_about_non_turku_address(resource_in_unit, user, caplog):
    resource_in_unit.resource_staff_emails = ['staff@turku.fi', 'outside@gmail.com']
    resource_in_unit.save()
    NotificationTemplate.objects.language('fi').create(
        type=NotificationType.RESERVATION_CREATED_OFFICIAL, is_default_template=True,
        short_message='short', subject='subject', body='Go to Varaamo.',
    )
    reservation = _personal_reservation(resource_in_unit, user)

    reservation.notify_staff_about_reservation(NotificationType.RESERVATION_CREATED_OFFICIAL)

    assert 'outside@gmail.com' in caplog.text
    assert 'staff@turku.fi' not in caplog.text
