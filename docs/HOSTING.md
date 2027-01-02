# Hosting TARA for other people

On your own machine, `python app.py` needs no login: it answers browsers on that machine only. A hosting server that
loads the app shows nothing until accounts are set up.

## Set up

1. Put the code and the files in [DATA_FILES.md](DATA_FILES.md) on the server, then `pip install -r requirements.txt`.
2. Choose a place for the accounts file, outside the code folder and on a disk that survives a restart:
   ```bash
   export TARA_ACCOUNTS_DB=/var/lib/tara/accounts.db
   ```
3. Make one account for each person. Press Enter at the prompt to have a strong password made and shown once:
   ```bash
   python -m access add engineer1
   ```
4. Start the app with the same setting, and `ANTHROPIC_API_KEY` if video analysis is wanted:
   ```bash
   gunicorn --worker-class gthread --workers 2 --threads 8 --timeout 600 --bind 127.0.0.1:8050 app:server
   ```
5. Put a web server or the hosting company's own front end before it to provide HTTPS, and pass on the `Host` header.
   Signing in works over HTTPS only: over plain HTTP the browser drops the session and shows the sign-in page again.

Do not host it with `python app.py`, which runs Flask's development server.

## Manage accounts

| To | Run |
|---|---|
| See who has an account | `python -m access list` |
| Change a password and sign the person out everywhere | `python -m access password NAME` |
| Remove an account and sign the person out everywhere | `python -m access remove NAME` |

Changes count at once, with no restart. Every account can do everything; there are no roles.

## How it behaves

| Rule | Value | Source |
|---|---|---|
| Shortest password | 15 characters | [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b/authenticators/#passwordver), for a password used without a second factor |
| Password storage | scrypt, N=2^15, r=8, p=3 | [OWASP Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html#scrypt) |
| Wrong passwords | After 5, wait 1 minute, doubling to 15 | Method from [OWASP Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html#account-lockout); the numbers are our judgement |
| Session | Ends after 1 hour unused, or 12 hours | Our judgement, within the bounds in [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html#automatic-session-expiration) |
| Cookie | `Secure`, `HttpOnly`, `SameSite=Lax` | [Flask web security](https://flask.palletsprojects.com/en/stable/web-security/) |

When a session ends in the middle of an appraisal, the page says so. Sign in again in a new tab and go on.

Someone who knows an account's name can keep it waiting by typing wrong passwords. People already signed in are not affected.

## Before opening it to others

- **Spending.** Anyone signed in can run video analysis, which costs money, and the app has no dollar limit of its own.
  Set a limit in the Claude Console, or start the app without `ANTHROPIC_API_KEY`: saved results still open.
- **Saved surveys are shared.** Everyone signed in sees the same surveys, and re-analysing one replaces its saved result.
- **Data licences.** The UNRA road file and UBOS markets have no clear licence. Showing them to others needs their consent.
