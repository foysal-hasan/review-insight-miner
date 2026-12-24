# API of Review insight miner

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Review insight miner

| Route | What it does |
|---|---|
| `GET /api/v1/review-insight-miner/sets` | Your review sets, newest first. |
| `POST /api/v1/review-insight-miner/sets` | Add reviews. The analysis runs in the background. Read the set until its status is no longer `analysing`. |
| `POST /api/v1/review-insight-miner/sets/csv` | A UTF-8 CSV file of up to 5 MB. |
| `POST /api/v1/review-insight-miner/sets/sample` | Invented reviews of earbuds, to try the product with. |
| `GET /api/v1/review-insight-miner/sets/{set_id}` | The status of a set, its period and AI findings. |
| `DELETE /api/v1/review-insight-miner/sets/{set_id}` | Delete a set with its reviews, counts, quotes and findings. |
| `POST /api/v1/review-insight-miner/sets/{set_id}/ai-read` | The AI replaces the word lists' opinions. Only verified quotes are kept. Up to 500 reviews. |
| `POST /api/v1/review-insight-miner/sets/{set_id}/brief` | The AI writes up to five findings. Claims without a verified quote are rejected. |
| `GET /api/v1/review-insight-miner/sets/{set_id}/aspects` | Aspects of a set, most mentioned first. |
| `GET /api/v1/review-insight-miner/aspects/{aspect_id}` | An aspect with its counts by month, and the number of quotes of each kind. |
| `GET /api/v1/review-insight-miner/aspects/{aspect_id}/quotes` | Quotes of an aspect, newest review first. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
