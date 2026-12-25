# Nodslip

Staff ask to spend company money, the right people decide, and everything is recorded in a history that cannot be quietly changed.

**Live demo:** https://nodslip.onrender.com (no account needed; the free server may need a minute to wake up)

Stages 1 to 5 of 9 are finished. Stage 6 turns the demo into a product that any company can join, and its first four steps, company sign-up, inviting staff, managing accounts, and setting budgets and first rules, work on a local copy. [PLAN.md](PLAN.md) has the full plan and the rules every stage follows.

**Built with:** Django 6.1, PostgreSQL 16, server-rendered pages, HTMX and plain CSS. Everything also works without JavaScript.

## What works now

- Sign-in, with a limit on wrong passwords
- Draft requests that only the writer can see
- Approval rules by amount, type of purchase, department and new suppliers, kept as numbered versions
- A route for each request: who must agree, in order, and why
- The route updates while the form is filled in
- Gapless request numbers
- Approving, refusing with a reason, and withdrawing
- Questions from an approver and replies from the person asking
- Changing a sent request, which asks everyone again
- Deputies for the days someone is away
- After three working days without an answer, the approver's manager may answer too
- A budget for each department and quarter, set by the finance director
- The last approval promises the money. If too little is left, the finance director must also agree, with a reason
- Approvals that run out after 60 days and give their money back
- Pages for an administrator: who holds each role, who has left, and which requests are stuck
- A new company sees the steps that are left, sets all its budgets on one page, and starts its own approval rules after a preview
- A public demo without passwords: each visitor gets a private copy of the made-up company for two hours and can switch between its people
- A history that the website's own database user cannot change
- A command that finds damage to the history

There is no page for editing rules yet. That is stage 7. Recording what was really bought comes in stage 8. Until then, "promised" means approved.

## Design decisions

| Decision | Reason |
|---|---|
| The website and the migrations use different database users | A fault in the website cannot change the history, because its user was never given that right |
| Each history entry holds a fingerprint of itself and the one before | Changing, removing or moving an entry breaks the chain from that point |
| `check_history` also rebuilds every request from its history | An intact chain is not enough if the request itself was changed |
| The database compares the requester with the person deciding | Nobody can approve their own request, even through a fault in the code |
| Steps hold a role, and the person is looked up when it matters | When someone leaves or changes team, waiting requests move to the right person |
| A decision stores who answered, for whom, and why they could | "Esi for Kofi" stays true after Kofi is back |
| The database refuses two deputies for one person on the same day | Two saves at the same moment cannot both pass |
| Silence never approves anything | A late request gains a second person who can answer, not an answer |
| An approver decides on the version they opened | Nobody approves an amount they did not see |
| Administrators choose who holds a role, but never themselves | Looking after people does not give the power to spend |
| A stuck request is shown to the administrator and never skipped | A missing person is a problem to fix, not a way round the rules |
| What is left is added up from the approved requests, not stored | There is no second number that could be wrong, and an expired approval stops counting by itself |
| The budget row is locked before the adding up | Two approvals cannot both use the last of the money |
| Decisions share a lock on the company, and changes to people or budgets take it alone | Approvals in different departments can be checked together, but nobody leaves and no budget changes halfway through one |
| Without a budget, every request goes to the finance director | A forgotten budget is noticed at once and does not mean unlimited money |
| Only the finance director sets budgets | Otherwise raising a budget would be a way round their answer |
| Each demo visitor gets a company of their own | Approving is the interesting part, and nobody sees what another visitor typed |
| The website asks the database to delete ended demos, and cannot delete anything else | The database decides what has ended. The function takes no arguments, so it cannot be pointed at a real company |
| Two copies are made in advance, and the database gives each one out once | Building one takes several seconds, which is too long for someone who has just arrived. The website can take a waiting copy but cannot give a running one more time |
| Only an empty company can be marked as a demo | A real company can never be marked and then cleaned away |
| The live website never receives the owner's database address | The start script uses it to update the tables, then starts the website without it |
| A live site refuses to start if the website could change the history | A wrong setting is found before the first visitor, not after |
| When all copies are in use, visitors share one to look at | A busy day never ends in an error page |
| A request keeps its rule version and its route | Publishing new rules does not change what is already waiting |
| Rules are data, checked before they are published | A set of rules that leaves some amount without an approver is refused |
| Before a company starts its rules, the app tries them on every person | Nobody can agree to their own request, so in a small company someone may have nobody to ask. It is better to see that first |
| Starting the rules and giving out roles take the same lock | An administrator may hold roles only until the rules start, and two clicks at the same moment cannot get round that |
| Purchases from one supplier within 30 days are added up | One large purchase cannot be split into small ones |
| HTMX asks the server for the route | The rules exist in one place, not again in the browser |
| A request gets its number when it is sent | Deleted drafts leave no gaps |
| A new request's key is made with the empty form | Pressing the button twice finds the first request and does not create a second |
| Drafts have no history | They are private notes until they are sent |
| Someone who may not see a request gets "not found" | The answer does not reveal that it exists |

**An honest limit:** someone who owns the database can switch the protections off and rebuild the whole chain. The history makes changes detectable, not impossible.

## Can two approvals spend the same money?

A test starts twelve approvals at the same moment, on twelve real database connections. Each is for GH₵ 400, and the budget has GH₵ 1,300 left, enough for three.

| Version of the code | Approved | Budget afterwards |
|---|---|---|
| As it is | 3 | GH₵ 100 left |
| Without the lock on the budget | 12 | GH₵ 3,500 over |
| With the lock taken after the adding up | 12 | GH₵ 3,500 over |

The other nine keep the yes they were given and wait for the finance director. The test is `test_many_approvals_compete_for_the_last_of_a_budget`.

## Run it locally

You need Python 3.12 or later and PostgreSQL 16. Create the two database users and the database once, as the PostgreSQL superuser. Change the host and port if yours are different, here and in `.env`.

```
psql -h 127.0.0.1 -p 5441 -U postgres -f db/init.sql
python -m venv .venv
.venv/Scripts/activate          (on macOS or Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
copy .env.example .env          (on macOS or Linux: cp .env.example .env)
python manage.py migrate --database owner
python manage.py seed
python manage.py runserver 8080
```

Migrations always need `--database owner`, because the website's user cannot create tables.

Open http://localhost:8080. The password for every sample person is `nodslip-demo-2026`:

- `ama@example.com` asks for things
- `kofi@example.com` manages Ama and is away this week. A question about a smoke machine waits for a reply
- `esi@example.com` is Kofi's deputy
- `selorm@example.com` is the administrator
- `yaw@example.com` is head of Events and manages Kofi
- `maame@example.com` is the finance lead. Two requests wait there, and the Events budget has money for one of them
- `kwesi@example.com` is the IT lead
- `efua@example.com` is the finance director, sets budgets and decides when a request goes over
- `nana@example.com` is the chief executive

`python manage.py seed --reset` starts the sample company again. All people, suppliers and prices are made up.

## Try the live settings

```
python scripts/live_check.py
```

This runs the same start steps as the live server, with a database of its own, and opens the public demo on http://localhost:8082. [docs/go-live.md](docs/go-live.md) has the steps for Render and Neon.

## Checks

The browser tests use the Chrome that is already installed.

```
pytest -n 4
ruff check .
ruff format --check .
python manage.py check_history
```

On some computers Chrome takes up to half a minute to close, after the last test has passed. For a quicker run, add `--ignore tests/test_browser.py`.

Two test runs at the same time need different database names. Set `TEST_DATABASE` for one of them.

Python follows PEP 8: 79 characters for code and 72 for comments and docstrings, both checked by Ruff.

The fonts are Atkinson Hyperlegible Next and Schibsted Grotesk, both under the SIL Open Font License in `static/fonts`. `static/htmx.min.js` is HTMX 2.0.11, under the 0BSD licence.
