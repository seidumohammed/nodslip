# Nodslip: company spend approvals

Status: stages 1 to 7 of 9 are built. The live site is https://nodslip.onrender.com. [README.md](README.md) says how to run it.

Nodslip is where staff ask to spend company money. The company's rules decide who must agree, based on the amount, the department, the type of purchase and what is left in the budget. Every step is recorded and cannot be quietly changed later.

Any company can sign up, and each one sees only its own people and requests. No real money moves through it.

## Who uses it

| Person | What they do |
|---|---|
| Staff | Ask to spend, follow the request, record what was bought |
| Approvers | Say yes, say no or ask a question. Name a deputy when they are away |
| Finance | Set budgets, decide over-budget requests, check receipts, download reports |
| Rules admin | Write, test and publish the approval rules. This role gives no power to approve |
| Auditor | Look at everything, change nothing, check that the record is intact |

One person can be both staff and approver, but never on the same request.

## What it must prove

| Claim | Proof |
|---|---|
| The right people decide | Tests for every rule, including amounts exactly on a limit |
| Nobody approves their own request | The database refuses it, even when the application code is skipped |
| A budget is never overspent by accident | A test where many approvals compete for the last of a budget, with the results published |
| The record can be trusted | Tests that try to edit, delete and reorder it, and a command that finds the damage |
| Rules can change safely | A page that shows which past requests a new rule would have treated differently |
| A page does not need a separate frontend to feel quick | Page size and speed measured and published, with every main task also working when JavaScript is off |

## What it shows that Tidebill does not

Both use Django and PostgreSQL, so the difference must be clear in an interview.

| | Tidebill | Nodslip |
|---|---|---|
| Pages | React app that talks to an API | Django sends finished HTML, and HTMX replaces small parts of it |
| Main difficulty | Money and time: renewals, refunds, a balanced ledger | People and rules: who may decide, in what order, under which version |
| Business rules | Written in code | Stored as data that an admin edits, tests and publishes |
| Permissions | Fixed roles in each workspace | Worked out for each request from its amount, department, deputies and requester |
| History | A ledger the database protects, and a simple activity log | One linked record of every decision, written by a database user that has no right to change it |
| Background work | Celery and Redis | Very little: deadlines are worked out when a page is opened |
| Interface tests | Small tests of dates, money and charts | Full journeys in a real browser with several people |

Tidebill's ledger already refuses changes through database triggers. Nodslip goes further with a separate database user, linked entries and a check that rebuilds each request from its history.

## The hardest problems and their rules

### 1. Rules that change while a request is waiting

1. Rules are published as numbered versions. A published version is never edited.
2. Sending a request saves its rule version and its **route**: the list of steps that must agree, and the reason for each.
3. Publishing new rules does not change requests that are already waiting. The publisher sees how many there are.
4. If waiting requests must follow the new rules, a rules admin moves them on purpose, with a written reason. Their approvals start again, and the requester and past approvers are told.
5. If the requester changes the amount, supplier, type, department or reason, the request gets a new revision, the current rules apply and earlier approvals stop counting.
6. An approver always decides on the revision they were looking at. If it changed after they opened the page, the decision is refused and the new version is shown.
7. Rules cannot be published if any department or amount would be left without an approver.

### 2. Approvers who are away or have left

1. A step belongs to a role, such as "head of Events", not to a name. The app works out who holds the role when someone decides.
2. An approver can name a deputy with a start and end date. The deputy signs in as themselves, and the record says "Esi Boateng for Kofi Mensah".
3. A deputy cannot pass the job on to another deputy.
4. After three working days without an answer, the approver's own manager may also decide. Nothing depends on a job running on time: the app compares dates when it checks who may act.
5. Silence is never a yes. Nothing is approved by waiting.
6. When someone leaves, finished decisions stay as they were and waiting steps go to whoever holds the role next.
7. If nobody can take a step, the request is marked as stuck and shown to the rules admin. It is never skipped.

### 3. Nobody approves their own request

1. The check is on the person, not the role. Being a manager, deputy or administrator does not get around it.
2. If the requester holds a step, or is the only deputy for it, the step moves to the approver's manager.
3. The chief executive's own requests go to the finance director.
4. One person who holds two steps decides once for both, but any request above GH₵ 5,000 needs two different people. If only one is left, the next person up is added.
5. The same requester's purchases from the same supplier within 30 days are added together when limits are checked, so one large purchase cannot be split into small ones.
6. The database also compares the requester with the person deciding, and refuses the row if they match.

### 4. Two requests that compete for one budget

Events has GH₵ 10,000 left. Two requests for GH₵ 7,000 are both one approval away from the end.

1. A budget belongs to a department and a quarter. A request counts against the quarter in which the money is needed.
2. Waiting requests do **not** hold money. The page shows them separately: spent, promised, waiting and left.
3. The last approval holds the money. The budget row is locked while this happens, so only one request gets it.
4. The other approval is kept, and the request gains an extra step: the finance director. The approver sees why.
5. The finance director can refuse, or approve over budget with a written reason. Nobody else can.
6. A held amount becomes spent when the purchase is recorded. Anything left over goes back to the budget.
7. If the purchase costs more than was approved, the difference needs a new request.
8. An approval lasts 60 days. After that it stops holding money at once, with no clean-up job needed.
9. A budget cannot be reduced below what is already spent and promised.

### 5. A record that cannot be edited

1. Every change and its history entry are saved together or not at all.
2. The website connects as a database user that can add and read entries but has no right to change or remove them. Database triggers refuse it as well.
3. Each entry carries a fingerprint made from its contents and the entry before it. Changing, removing or reordering one breaks the chain from that point.
4. Mistakes are corrected with a new entry. The old one stays.
5. A command checks the whole chain, then rebuilds every request from its history and compares the two.
6. Entries point to a staff number, not an email address, so personal details can be removed without breaking the chain.

**An honest limit:** someone who owns the database could switch the protections off and rebuild the whole chain. To make that visible, the latest fingerprint can be downloaded each day and kept somewhere else. The page will say "changes can be detected", not "impossible to change".

**Locks are always taken in the same order:** request, then budget, then history. This prevents two decisions from waiting for each other forever.

## Starting rules

An admin can change these. All amounts are in Ghana cedis.

| When | Who must agree |
|---|---|
| Up to 500 | Manager |
| Above 500, up to 5,000 | Manager, department head |
| Above 5,000, up to 25,000 | Manager, department head, finance lead |
| Above 25,000 | Manager, department head, finance director, chief executive |
| Software, any amount | Adds the IT lead |
| Supplier not used before, above 500 | Adds the finance lead |
| More than the budget has left | Adds the finance director |

Every rule that matches is used. Repeated steps are joined, and the order is always the same: manager, department head, specialists, finance, chief executive. Rules are choices in a form, never code typed by an admin.

## Technology

| Part | Choice | Reason |
|---|---|---|
| Application | Django, Python | Forms, sign-in, permissions and templates are built in, and this product is mostly forms and permissions |
| Pages | Django templates | One codebase, one language for the rules, and complete pages on slow phones |
| Quick updates | HTMX | Replaces part of a page with HTML from the server. No API or copied rules in the browser |
| Database | PostgreSQL | Row locks, checks, triggers and separate database users carry the most important rules |
| Styling | Plain CSS with shared variables | A small set of components, and no build step |
| Reminders | A Django command that is safe to run twice | Only emails need it. Celery and Redis are already shown elsewhere |
| Files | Receipts kept in PostgreSQL, 2 MB each | Render's free server does not keep files, and small files are saved together with the request |
| Tests | pytest, and Playwright for real browser journeys | Approval needs several people in turn, which is best tested as a journey |
| Hosting | One Docker image on Render, database on Neon | The same as Tidebill, so there is little new to learn |

**When this would be the wrong choice:** an app that must work offline, or a screen that changes with every movement, such as a drawing tool. That answer belongs in the interview notes.

**To test early:** that Neon allows the separate database user in rule 5.2. If it does not, the triggers and linked entries remain, and the README says so. Render's free hours are shared by all services in an account, and Tidebill uses them too.

Amounts are stored as whole pesewas. Exact versions are chosen when stage 1 starts. Python follows PEP 8, checked by Ruff from the first commit. The local address is http://localhost:8080, with its own database on the private PostgreSQL server.

## Stages

Each stage ends with passing tests, a browser check at desktop and phone size, and interview notes.

| Stage | What gets built | Main skill shown |
|---|---|---|
| 1. Ask and record | Sign-in, staff, departments, draft and send a request, one manager decides, linked history, separate database user, automated checks | Data modelling, server-rendered pages, database permissions |
| 2. Rules and routes | Versioned rules, matching, the route and its reasons, updated as the form is filled in | Business rules as data, HTMX |
| 3. People | Approver inbox, questions, revisions, own-request checks, deputies, leavers, late answers | Workflow states, permissions that depend on the request |
| 4. Budgets | Quarterly budgets, holding money, over-budget step, competing approvals test | Transactions, row locks, concurrency testing |
| 5. Go live | Private demo company for each visitor, switching between people, first live version | Deployment, safe public access |
| 6. Real companies | Company sign-up, invitations, accounts and passwords, own budgets and rules, then the demo is removed | Accounts, security, data protection |
| 7. Changing the rules | Rule editor, compare versions, try new rules on past requests, publish, move waiting requests | Versioning, safe change |
| 8. After the yes | Purchases, receipts, leftover money, reminder emails, spending reports, CSV files | File handling, SQL reporting |
| 9. Finish | Auditor pages, record check, accessibility, security and speed checks, case study | Running a finished product |

The app goes live after stage 5, when the main story works from start to finish.

## Rules that hold in every stage

- One function makes each change of state. It checks the person, takes the locks, saves the change and writes the history.
- The server decides who may act. A hidden button is never the protection.
- A request moves through fixed states: draft, waiting, approved, bought, with refused, withdrawn and expired as separate endings.
- Sent requests are never deleted.
- Each request shows why every step is there, in one plain sentence.
- Pressing a button twice records one decision.
- Someone who may not see a request gets "not found".
- A refusal, an over-budget approval and a move to new rules always need a written reason.
- Every main task works by keyboard, and without JavaScript.
- Dates and working days use Accra time. Monday to Friday are working days, and public holidays are not counted.

## Real companies

Decided on 25 December 2026: Nodslip becomes a real product that anyone can join, and the demo goes away.

| Step | What gets built | State |
|---|---|---|
| 1. Join | Create a company, with an email and password | Built |
| 2. Staff | Departments, invitations by link, choosing who approves | Built |
| 3. Accounts | Forgotten and changed passwords, closing a company and deleting its data | Built |
| 4. Budgets and rules | A company sets its own budgets and starts its own rules | Built |
| 5. Switch over | The demo is removed, and sign-up opens on the live site | Built |

- The live site was a demo until step 5. Its copies were deleted in the same update that opened sign-up.
- The privacy page asks people to write on GitHub with questions, because there is no contact address yet.
- Since stage 8, emails are confirmed by a link, once the site can send email. Someone can still sign up with an address that is not theirs, but then gets no emails about work.
- Sign-up says when an email already has an account. A site that can send email can hide this, and this one cannot yet.
- At most 20 companies can join in an hour, against automatic sign-ups.
- Until a company publishes its first rules, its administrator may give roles to themselves. A small company may have nobody else, and nothing can be approved yet. After that it takes a second administrator. Every appointment is in the history.
- An administrator could still invite a made-up colleague and make them the second administrator. The app cannot know who is real, but the history shows each step.
- A new company chooses three limits and three extra checks. The shape of the rules stays the same, so every amount always has someone to ask. The rule editor (stage 7) can change everything afterwards.
- Before the rules start, the app shows who could not ask for what. In a company of two, the owner has nobody to ask. The company may start anyway, except when nobody at all could ask.
- A role that falls empty later stops requests that need it. They are shown as stuck.
- Nobody can approve their own request, whatever roles they hold. A company needs at least two people.
- An administrator makes a link for someone who forgot their password. It works once, for one day, and the history records it. An administrator could use such a link themselves, so the owner's old password stops working and they notice. Since stage 8 people can ask for a link by email themselves. While email is not set up, an only administrator who forgets their password is locked out.
- Closing a company deletes everything, including the approval history. So it takes 14 days, everyone sees a message, and any administrator or holder of a company role can stop it. The database refuses a shorter notice. Someone who is alone in a company can delete it at once.
- There is no timer. A visit to the site after the 14 days does the deleting. Database backups keep a copy for as long as the host keeps them.
- Finance and the chief executive can download every request as a CSV file (stage 8). Receipts, budgets and the history are not in it.
- An invitation link works once, for seven days. Whoever opens it first can join in that name, so the administrator sends it privately. Links stop working when any administrator leaves or loses the job.

## Changing the rules (stage 7)

- An administrator can publish rules that ask less of a role they hold themselves. The page warns them, everyone can see who published each version and why, and the history records it. Asking a second administrator to agree would be safer, but many small companies have only one.
- The trial covers the last 365 days and at most 500 requests. It leaves out steps for a budget with too little left, because the money left at that time was different.
- A company can have at most 30 rules.
- Rules that are being edited are not saved. Closing the page loses them.
- People see a move on their own pages, and since stage 8 also by email.

## After the yes (stage 8)

- One request has one purchase. The person who asked records the amount, the day and the receipts. If they have left, finance does it.
- Nobody can record more than was approved. The difference needs a new request.
- The day must lie within the approval. Something bought in time may be recorded late, even if that puts the budget over, because the money is gone.
- What was not spent goes back at once. The person asking can also give up an approved request, which frees all of it.
- The finance lead, the finance director or the chief executive checks each purchase, but never their own. Until then the person can correct it, and the history keeps each version.
- Receipts are PDF, JPEG or PNG, 2 MB each and five for each purchase. A company can keep 50 MB and the whole site 300 MB, because the free database is small.
- Reports use the same quarter as the budgets: the one in which the purchase was needed.
- Ordinary staff see the totals of their own department. Types, suppliers and the CSV file are for finance, the chief executive and department heads, because a supplier's total can give away a single request.
- An email can arrive twice if the site stops at the wrong moment. It is never lost.
- Left out: quotes attached to a request, reading receipts automatically, and returning goods after finance has checked.

## Design

**Idea:** a request is a paper slip that collects signatures on its way through the company. Pages are calm and compact, because people open them many times a day.

**The memorable part:** the route strip. It shows everyone who must agree, in order, with the reason for each. It changes while the amount is being typed, so staff know before sending that GH₵ 5,001 needs one more person than GH₵ 5,000. The same strip then fills in as people decide.

| Use | Colour | On white | On the page background |
|---|---|---|---|
| Text | Ink `#1C2233` | 15.8 to 1 | 13.7 to 1 |
| Quiet text | Slate `#545C70` | 6.7 to 1 | 5.8 to 1 |
| Buttons and links | Plum `#6A2C70` | 9.5 to 1 | 8.3 to 1 |
| Approved | Green `#22693A` | 6.7 to 1 | 5.8 to 1 |
| Waiting | Amber `#8A4B08` | 6.8 to 1 | 5.9 to 1 |
| Refused and errors | Red `#A62B2B` | 7.0 to 1 | 6.1 to 1 |
| Field borders | Grey `#7B8396` | 3.8 to 1 | 3.3 to 1 |
| Page background | Mist `#ECEFF3` | | |

| Label | Text on background | Contrast |
|---|---|---|
| Approved | `#22693A` on `#E3F2E6` | 5.8 to 1 |
| Waiting | `#8A4B08` on `#FCEFD9` | 6.0 to 1 |
| Refused | `#A62B2B` on `#FBE6E4` | 5.8 to 1 |

These were calculated with the WCAG formula. All text passes the 4.5 to 1 minimum, and field borders pass the 3 to 1 minimum for controls. Every state has a word and a shape as well as a colour. Plum is used only for actions, so it is never confused with a decision.

**Type:** Schibsted Grotesk for headings and Atkinson Hyperlegible Next for everything else, served from our own site. Amounts line up in columns.

**New request**

```
+--------------------------------------------------------------+
| Nodslip     Requests   To decide 3   Budgets        Ama O.   |
+--------------------------------------------------------------+
|  New request                                                 |
|  What for    [ Stage lights for the spring launch     ]      |
|  Supplier    [ Brightwell Hire     v]  Type [ Equipment v]   |
|  Amount      [ GH₵ 7,800           ]   Needed [ 12 Feb   ]   |
|                                                              |
|  Who needs to agree                                          |
|  ( ) Kofi Mensah ---- ( ) Yaw Darko ------ ( ) Efua Sarpong  |
|      your manager         above GH₵ 500       above GH₵ 5,000|
|                                                              |
|  Events budget, Jan to Mar: GH₵ 10,000 left                  |
|  [ Send request ]   Save draft                               |
+--------------------------------------------------------------+
```

**Deciding**

```
+---------------------------------------+----------------------+
|  Stage lights for the spring launch   |  Your decision       |
|  GH₵ 7,800   Brightwell Hire          |  [ Approve ]         |
|  Asked by Ama Owusu, Events           |  [ Ask a question ]  |
|  Quote.pdf                            |  [ Refuse ]          |
|                                       |                      |
|  (x) Kofi Mensah   approved, 9 Jan    |  After this:         |
|  (x) Yaw Darko     approved, 12 Jan   |  GH₵ 2,200 left in   |
|  ( ) You           finance lead       |  the Events budget   |
+---------------------------------------+----------------------+
|  History                                                     |
+--------------------------------------------------------------+
```

On phones the route strip becomes a vertical list, and the decision buttons stay within reach at the bottom.

## Name

**Nodslip** is the suggested name: a slip that needs a nod. It is short and says what the product does.

Checked on 24 December 2026: `nodslip.com` was not registered, the GitHub name `nodslip` was not taken, and one web search found no product or company with this name. This is not a trademark check. Do one before using the name for a real business.

Other names that were free in the same domain and GitHub check: Okayslip, Askandsign.

## Not planned

Paying suppliers, company cards, travel and expense claims, several currencies, tax, links to accounting software, single sign-on, public holiday calendars, reading receipts automatically, approving from an email and a mobile app.

## Sample data

A made-up design and events company, Larkfield Studio, with about 30 staff in five departments: Design, Events, Sales, Operations and People. It has about 25 made-up suppliers, three versions of the rules and a year of about 250 requests. It is used only for development and tests. It has 17 requests and two versions of the rules. That was enough to try new rules on, so it did not grow in stage 7.

The data includes the difficult cases on purpose: an approver who is away, one who has left, a request sent under old rules, two requests that compete for one budget, a split purchase and an approval that expired. All names, prices and suppliers are invented.
