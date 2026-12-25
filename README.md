# Nodslip

Staff ask to spend company money, the right people decide, and everything is recorded in a history that cannot be quietly changed.

**Live site:** https://nodslip.onrender.com. Anyone can create a company there. The free server may need a minute to wake up.

Stages 1 to 8 of 9 are finished. Companies sign up, invite their staff, set budgets, choose their approval rules, record what was bought and see where the money went. [PLAN.md](PLAN.md) has the full plan and the rules every stage follows.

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
- A rule editor. Before new rules are published, a page shows what changes, who could get stuck, and which requests of the last year would have asked other people
- Every version of the rules, with who published it and why, and a comparison of any two
- Moving waiting requests to newer rules, on purpose and with a reason. Everyone is asked again and told why
- Company sign-up, invitations by link, password links from an administrator, and closing a company, which deletes its data
- A page that says plainly what is kept and who sees it
- Recording what was bought, with photos or PDFs of the receipts. What was not spent goes back to the budget
- Finance checks each purchase, or sends it back with a reason
- Emails when a request needs you, when yours is answered, after three working days, and before an approval runs out. Also for forgotten passwords and invitations
- Reports by quarter or year: budget, spent, promised and left, by department, type and supplier, and how long answers take
- A CSV file of the requests, for finance and department heads
- A history that the website's own database user cannot change
- A command that finds damage to the history

Emails need two settings, described in [docs/go-live.md](docs/go-live.md). Without them everything else works.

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
| The live website never receives the owner's database address | The start script uses it to update the tables, then starts the website without it |
| A live site refuses to start if the website could change the history | A wrong setting is found before the first visitor, not after |
| A request keeps its rule version and its route | Publishing new rules does not change what is already waiting |
| Moving a request changes its rules and nothing else | The amount, the 30-day total and "new supplier" stay as they were, so nothing gets easier because time has passed |
| Each request keeps the facts its rules looked at | New rules can be tried on old requests exactly. A test tries each sample request again and gets its own route back |
| The trial uses the people of today for both versions | Only the rules make a difference, not who has joined or left |
| Publishing names the version it started from | Two administrators cannot undo each other's work without noticing |
| Rules being edited travel in the form and are not saved | There is no half-finished version to look after, and every button works without JavaScript |
| Administrators see amounts and types in the trial, not titles or reasons | They look after the rules and are not part of the request |
| Rules are data, checked before they are published | A set of rules that leaves some amount without an approver is refused |
| Before a company starts its rules, the app tries them on every person | Nobody can agree to their own request, so in a small company someone may have nobody to ask. It is better to see that first |
| Starting the rules and giving out roles take the same lock | An administrator may hold roles only until the rules start, and two clicks at the same moment cannot get round that |
| The website asks the database to delete closed companies, and cannot delete anything else | The database decides whose 14 days are over. The function takes no arguments, so it cannot be pointed at another company |
| Purchases from one supplier within 30 days are added up | One large purchase cannot be split into small ones |
| HTMX asks the server for the route | The rules exist in one place, not again in the browser |
| A request gets its number when it is sent | Deleted drafts leave no gaps |
| A new request's key is made with the empty form | Pressing the button twice finds the first request and does not create a second |
| Drafts have no history | They are private notes until they are sent |
| An email is saved in the same transaction as the change it is about | There is never an email about something that did not happen, and none is lost when the site stops |
| The text of an email is written when it is sent | An email that is no longer true is dropped, and no working link is stored |
| Work emails go only to confirmed addresses | Someone who mistypes an address does not send company matters to a stranger |
| The type of a receipt is read from the file itself | A name or a browser can say anything |
| Finance checks the version they opened | Nobody agrees to a receipt they did not see |
| The website can delete a receipt's file but not its record | A wrong file can go, and the history still shows that it existed |
| Reports read the same requests as the budgets | The two can never show different numbers |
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

## Try it with two people

You need two people, because nobody can approve their own request. Create a company, invite a second person and open their link in a private window. The first page lists the steps that are left. When you have finished, close the company under your name at the top. With two people the deletion takes 14 days, and with one it happens at once.

## From demo to product

Until December 2026 the live site was a demo that gave each visitor a private copy of a made-up company. The migration that ended it deletes only those copies. It was rehearsed on a database with four copies and one real company, and the real one was untouched. The `demo` folder now holds only old migrations, which a new database still needs.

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

This runs the same start steps as the live server, with a database of its own, and opens the site on http://localhost:8082. [docs/go-live.md](docs/go-live.md) has the steps for Render and Neon.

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
