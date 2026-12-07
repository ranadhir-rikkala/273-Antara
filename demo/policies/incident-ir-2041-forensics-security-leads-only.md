# Incident IR-2041 forensic findings (security leads only)

Restricted: security leads only. Contains details of an open investigation.

## What happened

On November 18, 2026 an attacker used a **leaked CI deploy token** to read build artifacts from the internal package registry.

- Initial access: the token was committed by mistake to a public fork of the `billing-export` repository.
- Attacker IP addresses were traced to the hosting range **203.0.113.0/24**.
- No customer data was accessed. Build artifacts for three internal tools were downloaded.

## Containment

- The token was revoked at 14:32 UTC on November 18, 2026.
- All CI tokens were rotated on November 19, 2026.
- Lead investigator: the on-call security lead.

## Status

The investigation stays open until the registry audit finishes. Do not discuss IR-2041 outside the security-leads group.
