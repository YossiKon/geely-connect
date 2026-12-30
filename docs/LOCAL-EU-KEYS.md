# European Geely app setup

The European `com.geely.global` app uses a different regional identity,
vehicle gateway and app identity from the Australian/SEA app. Explicitly selecting
the European server routes authentication, discovery, status and renewal requests
consistently through the European services. Account country does not select a server.

This support requires app keys supplied by the installation owner. The
repository does not provide the five European signing/encryption values,
APKs, native libraries, a key download service or an automatic extractor.
The existing legacy and SEA implementations retain their protocol constants.

## Local file

Obtain the values independently from an app copy you are entitled to analyze.
Keep that material private. Supplying values yourself does not automatically
authorize redistribution or every use of the app or service.

Create a JSON object with exactly these five string fields:

| Field | Meaning |
| --- | --- |
| `hmac_access_key` | European application identity |
| `hmac_secret` | European identity-service signing material |
| `snc_secret` | European vehicle-gateway signing material |
| `vin_key_hex` | Original AES key bytes, encoded as hexadecimal |
| `vin_iv_hex` | Original AES IV bytes, encoded as hexadecimal |

There are no working example values. The AES fields must encode the original
bytes, not the ASCII representation of a hexadecimal string. The key must
contain 16, 24 or 32 bytes, and the IV 16 bytes. Host and path overrides are
not accepted.

Save the file as `geely_eu_app_keys.json` beside `configuration.yaml`
(normally `/config/geely_eu_app_keys.json`). Restrict access to the Home
Assistant user. Do not paste it into an issue, PR or diagnostics report.

## Home Assistant setup

After installing the integration and restarting Home Assistant, select
**New Geely EM app platform (Zeekr backend) - experimental**. In its login form,
set **New-app server region** to **Europe (requires local app keys)**, then select
your account country. The setup shows these choices in the language of your Home
Assistant profile; here they are named in English. Successful operation has so far been verified only in
Spain, France and Germany.

The default server remains **Australia / SEA (existing new-app server)**, even
when the country field is GB. Existing new-app entries without a saved server
choice also stay on SEA, including entries with a European country. They do not
need a key file. Europe is an explicit opt-in, saved separately from country and
remembered during reauthentication and reconfiguration. To move an existing entry
to Europe, reconfigure it and choose Europe explicitly.

Enter your Geely email and password directly in Home Assistant. The new app
requires a password, so complete its account setup on your phone first.
Manual polling and leaving password storage unchecked are suitable for an
initial discovery test. Signing in may disconnect the app's existing session.

Missing or invalid local keys stop setup before any login request. An
existing European entry also waits for a valid file when Home Assistant
restarts. It does not silently fall back to the SEA servers.

Values the European identity gateway refuses at the first request, with an
HTTP 401 answer such as `Invalid access key`, stop setup with the same
message: that gateway checks a request's signing values before any sign-in.
The warning in the log names the call,
`zeekr login rejected at loginByEmailEncrypt (identity gateway): ...`, and
masks the access key wherever the answer names it.

The file is loaded during setup, reauthentication and restoration of an
existing entry. Session renewal uses the same in-memory regional profile.
After replacing the file, reload the integration or restart Home Assistant.

## Storage and diagnostics

App keys stay in the local file and runtime memory. They are not copied into
the config entry or diagnostics. The profile's representation hides them,
and both log and diagnostic redaction cover their field names.

This feature does not encrypt the JSON file. Home Assistant backups may
include it, so protect the backups too. `.gitignore` excludes common private
filenames; review all files before publishing anything.

## Validation limits

A Spanish E2 owner verified discovery with Android app 1.1.1 in a preceding
experimental build. The local-file variant was then installed in the same
Home Assistant instance: restoring its existing session and manually reading
vehicle status worked. A fresh live login and forced session expiry were not
retested on that variant, and remote commands were not exercised during
validation.

A French E2 Max+ owner later set up a new entry on v1.56.0: discovery worked,
the sensors populated, and lock and unlock moved the car.

On 2026-12-14 a German E2 owner reported the status reads coming in (battery,
range, doors, tires, location, consumption and service) and each of these
commands working at the car: lock and unlock, charging start and stop, climate
on and off, defrost, steering-wheel heating, seat heating, and opening and
closing the windows (#139). The remote commands not named in these reports
still need independent validation.

Automated tests use invented keys and fake accounts to exercise regional
signatures, login, discovery, renewal, local-file validation and isolation
between installations. They contact no vehicle or vendor account.

## Header provenance

The additional EU IDaaS `Tmp-Tenant-Code` and the retained SNC `X-APP-ID` are
based on static inspection of the owner's Android `com.geely.global` 1.1.1 app,
not a captured login exchange. In `com.zeekr.overseas.common.utils.m.A`, the
common header map includes `Tmp-Tenant-Code` after the region-specific setup,
including the EU branch. In `tj.j.e`, the GEELY brand branch returns the existing
`GEELYSEACH001M0001` application ID independently of country.

These observations support retaining the values used by the experimental build;
they do not prove either header is necessary on every EU endpoint. New entries
in France and Germany have since signed in and read their cars with both
headers in place (see [Validation limits](#validation-limits)). No forced
session renewal has been reported. SEA header behavior is unchanged.
