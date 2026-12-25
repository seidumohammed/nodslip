# Putting Nodslip online

The site runs on Render and the database on Neon. Both have a free plan. You need an account with each, and the code in a GitHub repository.

Never paste a database address or password into a chat, an issue or a file in the repository. It belongs only in Render's own page.

## Steps

1. **GitHub:** the code is in the `nodslip` repository. Render waits for its checks to pass.
2. **Neon:** open the `nodslip` project (Frankfurt, the same region as the site), choose Connect and copy the address. Keep the owner that Neon made with the project. Do not create another database user on Neon's pages: users made there may write to every table.
3. **Render:** choose New, then Blueprint, and pick the repository. If it is not listed, give Render access to it on GitHub. Do not paste its web address as a public repository: Render then never deploys a new version by itself. Render reads `render.yaml` and asks for `OWNER_DATABASE_URL`. Paste the Neon address there. Check that the plan says Free, then apply.
4. Wait for the first start. The log should say "The website's user cannot change the history." If the database gives the website too many rights, the site refuses to start and names the table.

## What happens at each start

`scripts/start.py` creates the website's own database user, updates the tables, checks the user's rights and prepares the shared view-only company. Then it starts the website without the owner's address. The website never has it.

## Check after going live

- Open the site, start a demo, approve a request and leave.
- Open it in a private window and start another. The first copy must not be visible.
- Open `/sign-in`. It should say "Not found".
- Note how long starting a copy takes. On 25 December 2026 it took about 8 seconds online, and 3 to 4 seconds on the development computer. Other pages took under a second.

## Settings to consider later

| Setting | Meaning |
|---|---|
| `DEMO_COPIES` | How many private copies can be open at once. 30 if not set |
| `DEMO_READY` | How many of those are made in advance. 2 if not set, and 0 turns it off |
| `VISITOR_ADDRESS_HEADER` | The header with the visitor's address. With it, one address gets five private copies an hour. Without it, only the total is limited |

`VISITOR_ADDRESS_HEADER` is not set, because Render does not document clearly which header a visitor cannot invent. `CF-Connecting-IP` is the likely one. Check on the live server that a value you send yourself is replaced before you switch it on.

## New versions

With GitHub connected, Render deploys each push after its checks pass. If a version does not appear, open the service in Render and choose Manual Deploy, then Deploy latest commit.

## Known limits of the free plan

- Render stops a free site that nobody uses. The next visitor waits while it starts.
- The free hours are shared by every free service in the account.
- Copies that have ended are deleted when the site is next used, at most ten minutes later. While the site is stopped they stay in the database, but nobody can open them.
