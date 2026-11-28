# ADR 0005: No biometrics; video retention

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Some evidence (hardware demos, defense sessions) involves video. Face or voice identification and emotion analysis would make the platform process special-category personal data under KVKK and GDPR, raise bias concerns, and add little to judging engineering work. Raw video is also large and costly to store.

## Decision

- **No biometrics:** no face recognition, voice identification or emotion analysis.
- **Faceless video is allowed:** candidates may record only hands, screens and equipment.
- **Retention:** raw video is deleted after evaluation is final; only evaluation results (and minimal derived evidence such as a few frames or a measured value) are kept.
- Users must be **18 or older**.

## Alternatives considered

- **Face match for identity assurance:** stronger against impersonation, but biometric processing, consent burden and bias risk outweigh the benefit at this stage.
- **Keep raw video indefinitely:** useful for appeals, but expensive and a larger privacy liability.
- **Allow minors with parental consent:** adds legal complexity and conflicts with LLM provider terms.

## Consequences

- Identity assurance relies on per-candidate parameters, defense consistency with the report, and integrity flags instead of biometrics.
- Appeals are decided from retained results and derived evidence, within a defined appeal window before deletion.
- Age is self-declared at onboarding and stored with the consent records.
