# Putting Nodslip online

The site runs on Render and the database on Neon. Both have a free plan. You need an account with each, and the code in a GitHub repository.

Never paste a database address or password into a chat, an issue or a file in the repository. It belongs only in Render's own page.

## Steps

1. **GitHub:** the code is in the `nodslip` repository. Render waits for its checks to pass.
2. **Neon:** open the `nodslip` project (Frankfurt, the same region as the site), choose Connect and copy the address. Keep the owner that Neon made with the project. Do not create another database user on Neon's pages: users made there may write to every table.
3. **Render:** choose New, then Blueprint, and pick the repository. If it is not listed, give Render access to it on GitHub. Do not paste its web address as a public repository: Render then never deploys a new version by itself. Render reads `render.yaml` and asks for `OWNER_DATABASE_URL`. Paste the Neon address there. Check that the plan says Free, then apply.
4. Wait for the first start. The log should say "The website's user cannot change the history." If the database gives the website too many rights, the site refuses to start and names the table.

## What happens at each start

`scripts/start.py` creates the website's own database user, updates the tables and checks the user's rights. Then it starts the website without the owner's address. The website never has it.

## Check after going live

- Open the site. The first page should offer "Create a company".
- Create one. The first page then lists the steps that are left.
- Invite a second person and open the link in a private window.
- Send a request as one person and approve it as the other.
- Open `/privacy` and check that it is still true.
- To remove a test company with one person, choose your name at the top and close it. With two people it takes 14 days.

## Still to decide

- **Email:** without it, addresses are not confirmed, and an only administrator who forgets their password cannot get back in.
- **A contact address** for the privacy page.

## New versions

With GitHub connected, Render deploys each push after its checks pass. If a version does not appear, open the service in Render and choose Manual Deploy, then Deploy latest commit.

## Known limits of the free plan

- Render stops a free site that nobody uses. The next visitor waits while it starts.
- The free hours are shared by every free service in the account.
- Companies that closed are deleted when the site is next used after their 14 days. While the site is stopped they stay in the database, but nobody can open them.
