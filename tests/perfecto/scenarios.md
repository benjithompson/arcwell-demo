# Arcwell portal: Perfecto AI scenarios

Plain-language scenarios for Perforce Autonomous Testing (Perfecto AI), for the Arcwell web portal. They follow
the rules of the `perfecto-ai-steps` skill. The scenarios exist in Autonomous Testing:

| Item | Name | ID |
| --- | --- | --- |
| Application | Arcwell Health portal (web) | 466 |
| Environment | Arcwell portal – Chrome desktop (Chrome on Windows 11) | 639 |
| Scenario 1 | Arcwell Health - Member checks the visits left | 2412 |
| Scenario 2 | Arcwell Health - Clinic checks eligibility | 2413 |
| Scenario 3 | Arcwell Health - Clinic submits a claim | 2414 |
| Suite | Arcwell Health – Core (2412, 2413, 2414) | 781 |
| Suite | Arcwell Health – Smoke (2412) | 782 |

The steps were uploaded verbatim and read back (2026-11-24). Not run yet: run the Smoke suite first, then Core.
In Autonomous Testing, step 1 holds the real tunnel host instead of `<PUBLIC_URL>`.

- **Target:** `<PUBLIC_URL>/arcwell/`. Open the public URL in Demo Control first (**Test environments → Access for Perfecto and BlazeMeter cloud**; CLI: `platform/bin/env expose --apply`).
  The environment must use random secrets, because `env expose` refuses dev secrets.
- **Browsers and devices:** desktop Chrome and Safari for the provider portal; an iPad and an Android phone for the
  member portal (many members are 65 or older and use a tablet).
- **Data:** the baseline accounts. The password of every account is `demo-password`.
- **Web start step:** the skill measured `Open the app "<name>"` for native apps. For a web page, the first step
  opens the URL in the browser (inferred, not measured yet).

## Scenario 1: Member checks the visits left

Read-only. It changes no data.

```text
A: Open the web page "<PUBLIC_URL>/arcwell/" in the browser
A: If the "Sign out" button shows at the top right, sign out with "Sign out"
A: Wait up to 15 seconds until the page shows "Care for the way you move."
A: In the sign-in card, select "Member" in the "Member" and "Provider" switch at the top
A: Type "maria.delgado@member.arcwell.test" into the "Email" field
A: Type "demo-password" into the "Password" field
A: Sign in with the "Sign in" button below the "Password" field
A: Wait up to 20 seconds until the page shows "Hello, Maria"
V: Verify the member card shows the member ID "AW100000101"
V: Verify the "Your benefits" card shows "Chiropractic"
V: Verify the "Fitness program" card shows "Mission Valley Fitness"
A: Open the claims list with "Claims" in the top navigation
A: Open the first claim in the list
A: Wait up to 15 seconds until the page shows "Explanation of benefits"
V: Verify the page shows "This is not a bill."
A: Sign out with "Sign out" at the top right
A: Wait up to 15 seconds until the page shows "Care for the way you move."
```

## Scenario 2: Clinic checks eligibility

Read-only. It asks the health plan in real time (a partner seam).

```text
A: Open the web page "<PUBLIC_URL>/arcwell/" in the browser
A: If the "Sign out" button shows at the top right, sign out with "Sign out"
A: Wait up to 15 seconds until the page shows "Care for the way you move."
A: In the sign-in card, select "Provider" in the "Member" and "Provider" switch at the top
A: Type "frontdesk@harborview.provider.arcwell.test" into the "Email" field
A: Type "demo-password" into the "Password" field
A: Sign in with the "Sign in" button below the "Password" field
A: Wait up to 20 seconds until the page shows "Harborview Chiropractic"
A: Open the eligibility form with "Eligibility" in the top navigation
A: On the "Check eligibility" page, type "AW100000103" into the "Member ID" field
A: On the "Check eligibility" page, type "Hayes" into the "Last name" field
A: On the "Check eligibility" page, set the "Date of birth" field to January 27, 1971
A: Check eligibility with the "Check eligibility" button
A: Wait up to 30 seconds until a result card shows "Robert Hayes"
V: Verify the result card shows "Not eligible"
V: Verify the result card shows "Coverage is not active on the date of service"
A: Sign out with "Sign out" at the top right
A: Wait up to 15 seconds until the page shows "Care for the way you move."
```

## Scenario 3: Clinic submits a claim

**It changes data**: each run adds a claim and uses one chiropractic visit of Daniel Kim (`AW100000102`, Summit PPO,
20 chiropractic visits a year). Visits 7 to 18 go to clinical review, which approves them, so the result stays
"Approved". From visit 19 the review denies the claim. Thus the scenario is stable for 18 runs in one environment per
year. To restore the baseline, use Demo Control: **Test environments → Reset test data** (this resets the whole
environment). For more runs, make an `active-member` data pack before each run on **Run tests → Make a data pack**,
and use its member ID instead.

```text
A: Open the web page "<PUBLIC_URL>/arcwell/" in the browser
A: If the "Sign out" button shows at the top right, sign out with "Sign out"
A: Wait up to 15 seconds until the page shows "Care for the way you move."
A: In the sign-in card, select "Provider" in the "Member" and "Provider" switch at the top
A: Type "frontdesk@harborview.provider.arcwell.test" into the "Email" field
A: Type "demo-password" into the "Password" field
A: Sign in with the "Sign in" button below the "Password" field
A: Wait up to 20 seconds until the page shows "Harborview Chiropractic"
A: Open the claim form with "Submit a claim" in the top navigation
A: On the "Submit a claim" page, type "AW100000102" into the "Member ID" field
A: On the "Submit a claim" page, choose "M99.03 · Segmental and somatic dysfunction of lumbar region" in the "Primary diagnosis (ICD-10)" list
A: On the "Submit a claim" page, choose "98941 · Chiropractic manipulative treatment, 3-4 regions" in the "Procedure (CPT)" list
A: Submit the claim with the "Submit claim" button
A: Wait up to 30 seconds until a card shows a claim number that starts with "CLM"
V: Verify the claim card shows "Approved"
V: Verify the claim card shows "Plan pays"
A: Sign out with "Sign out" at the top right
A: Wait up to 15 seconds until the page shows "Care for the way you move."
```

## Not migrated

| Fact | Why |
|---|---|
| The claim event on Kafka and the payment run | Not on the screen. The API tests and the EDI batch check them. |
| The 999 and 277CA acknowledgments | EDI, not UI. `tests/tools/edi_batch.py` checks them. |
