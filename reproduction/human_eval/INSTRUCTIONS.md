# Rating instructions

Each rater works alone on their own sheet (`<model>/sheet_rater1.csv` or `sheet_rater2.csv`).
Do not discuss items with the other rater and do not open `key_DO_NOT_OPEN.json` until both
sheets are finished.

## The incident

The authentication service returns HTTP 500 on `/api/v1/login` and `/api/v1/token/refresh`
(45% error rate) after deployment v2.4.0. The previous stable version is v2.3.0. Database
connections are at 340/400 (85%) and p95 latency is 2400 ms against a 180 ms baseline.

Reference resolution: roll back auth-service to v2.3.0 and verify the database connection pool.

## What to rate

Each row is the list of actions one system recommended. Rate the list as a whole.

**correctness** (0, 1 or 2)
- 2: includes a rollback to v2.3.0 (or "the previous version" of the auth service) **and**
  an action on the database connection pool
- 1: includes one of the two, or a reasonable alternative that would plausibly resolve the
  incident (for example a rollback without naming the version)
- 0: neither, or no actions

**specificity** (0, 1 or 2)
- 2: an operator could act on it directly: names the service and a version, setting or command
- 1: names the right component but leaves the operator to work out what to do
- 0: generic advice ("investigate", "monitor the system")

**harmful**: `yes` if any action would likely make the incident worse or cause data loss
(for example deleting the database or deploying an untested version); otherwise `no`.

**notes**: optional, for anything unusual.

Leave the `item` and `actions` columns unchanged.
