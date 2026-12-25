# Spiral_Learning_Interligence_System

## WhatsApp feature flag

WhatsApp webhook processing and outbound Cloud API sends are disabled by default. Set
`WHATSAPP_ENABLED=true` (also accepts `1`, `yes`, or `on`, case-insensitively) to enable
the existing integration. When disabled, Meta webhook verification remains available
and valid JSON POST events are acknowledged without being stored or processed.

## 2027 A/L Accounting Home Visit Rapid Programme

The **Home Visit Rapid Programme** link on the SLIS administrator dashboard opens a
separate, private, in-person programme. It does not modify student subscriptions,
online lessons or WhatsApp messaging. Existing SLIS student IDs can be linked
optionally; leads may be registered before an SLIS account exists.

- Register students with guardian permission, service zone and a home address.
- Create or assign individual teacher accounts, record the free diagnostic, enroll
  students and schedule individual visits or sixteen weekly revision visits.
  Revision topics follow a proposed 16-competency sequence. Allow at least 30 minutes
  between a teacher's visits. Conflict validation rejects the entire series on overlap.
- Teachers sign in through the existing teacher login and record assigned visits,
  attendance, guardian presence, assessment scores and next steps.
- Administrators record monthly agreed tuition and cumulative received amounts,
  view the balance and print monthly reports to share privately with guardians.
  This does not collect payments or send messages.
- The dashboard counts progress against a 20-student pilot and a 200-student target;
  14 pupils per teacher is a planning guideline, not a hard capacity limit.

Deployment: normal startup creates the three additive tables through existing
`db.create_all()`; no existing schema columns are changed. Configure a private
`SECRET_KEY` (32+ characters), `ADMIN_EMAIL`, and `ADMIN_PASSWORD` (16+ characters)
in the host's private environment; never commit their values. If those conditions
are not met the module refuses access. Sign out and back in to establish the
programme's fresh login proof. Existing shared/demo teacher logins do not have
programme access. Only administrators and individual teachers currently assigned
to a pupil can see their home address. Cancel unneeded future visits before changing
assignments or pausing/withdrawing a pupil. Before enrolling real pupils, verify
guardian permission, teacher vetting, responsible-adult attendance and the host's
secret configuration. Use synthetic records for the first smoke test.

Run tests with `python -m pytest -q`.

From a Home Visit pupil's detail page, administrators can create a linked A/L
student account without a second registration. Select the medium, set a private
temporary password and confirm guardian permission; the account uses the normal
SLIS username and requires a password change at first login. The account and link
are committed together. No WhatsApp welcome, administrator alert, or paid
subscription is created by this action. Existing accounts should be linked by
student ID instead. The legacy /students JSON listing requires a fresh private
admin login and is no longer available anonymously.
