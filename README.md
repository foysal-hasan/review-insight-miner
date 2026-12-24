# Review insight miner

Turn product reviews into praise and complaints per aspect, with the quotes behind every number.

![Complaints and praise per aspect, the change by month, and the quotes behind them](docs/images/main.png)

The product in the picture and its reviews are invented. The finding was written by hand and sent through the real
checks, because this version has not been tried with the live model.

## What it does

For product teams with more reviews than they can read.

- Upload a CSV of reviews. The app counts praise and complaints for aspects such as battery, sound or delivery.
- See each aspect by month, and whether the second half of the period is better or worse than the first.
- Open an aspect to read the exact words behind its numbers, with review id, date and rating.
- Let AI read up to 500 reviews again. It understands sarcasm and other topics better than word lists can.
- Let AI write up to five findings, each with quotes and a next step.

## How it works

```
reviews.csv ─► split into clauses ─► aspect and opinion by word lists ─► counts, trend, quotes
                      (or: AI reads 25 reviews at a time, quotes are checked) ─┘        │
                                                                                         └─► AI findings, checked
```

1. A review is split at sentence ends, commas and words like "but", so one review can praise and complain.
2. Word lists find the aspect and the opinion of each clause. "Not bad" counts as praise.
3. Reviews are counted, not clauses. A review with praise and complaints about one aspect is "mixed".
4. The two halves of the period are compared with Fisher's exact test. With more aspects, the evidence must be stronger
   before the app says that one got better or worse. Below five opinions in a half, it does not compare.

## Where AI is used, and how it is checked

The first result uses word lists and no AI.

**Reading again.** Claude names the aspect and opinion and copies a quote. Code drops every opinion whose quote is not
in the review it names, and lists it. All counts come from code. If the reading stops halfway, the next one continues
after the last finished batch.

**Findings.** Claude gets the counts and up to 20 quotes per aspect. A finding is removed if its aspect is unknown, if
its claim contains digits or a percent sign, or if none of its quotes is in a review about that aspect. The counts below
a finding are added by code.

A quote proves that somebody wrote it. It does not prove that the opinion was understood correctly or that the claim is
fair. The next step of a finding is not checked. Without an API key, everything except these two tasks works.

Both tasks have not been tried with live model output. The tests use prepared answers. How often the word lists judge
an opinion correctly has not been measured either.

## Try it with the API

Create a key on the account page.

```sh
curl http://127.0.0.1:8000/api/v1/review-insight-miner/sets/csv \
  -H "Authorization: Bearer $KEY" -F name="Kettle K2" -F reviews=@reviews.csv
```
```json
{"id": "01a2a69a-473f-7571-ae99-0a64d07f2538", "status": "analysing", "review_count": 140,
 "first": "2026-03-01", "last": "2026-10-09", "source": "rules", ...}
```

```sh
curl "http://127.0.0.1:8000/api/v1/review-insight-miner/sets/01a2a69a-473f-7571-ae99-0a64d07f2538/aspects?limit=1" \
  -H "Authorization: Bearer $KEY"
```
```json
[{"id": "01a2a69a-4778-7219-9c90-5545545f485e", "name": "build", "reviews": 84, "positive": 37, "negative": 47,
  "mixed": 0, "neutral": 0, "rating": 2.81, "change": {"since": "2026-07", "before": 0.324, "after": 0.745,
  "before_n": 37, "after_n": 47, "p": 0.00016, "direction": "worse"}}]
```

```sh
curl "http://127.0.0.1:8000/api/v1/review-insight-miner/aspects/01a2a69a-4778-7219-9c90-5545545f485e/quotes?sentiment=negative&limit=2" \
  -H "Authorization: Bearer $KEY"
```
```json
[{"review_id": "K140", "date": "2026-10-09", "rating": 2.0, "sentiment": "negative",
  "quote": "Case is dented and the package was open"},
 {"review_id": "K136", "date": "2026-10-03", "rating": 1.0, "sentiment": "negative",
  "quote": "Support ignored me when the hinge broke"}]
```

## Limits

- English only, and the word lists suit consumer electronics. Edit `src/products/review_insight_miner/data/lexicon.json` for other products.
- Word lists miss sarcasm and opinions without a listed word, such as "could be better". Two aspects in one clause get
  the same opinion: "the battery is great unlike the sound" counts as praise for both.
- CSV in UTF-8 with commas and the columns `date` (like 2026-05-31) and `text`. `id` and `rating` (0 to 5) are optional.
- At most 20,000 reviews, 20 years and 5 MB per set, and 20,000 characters per review. Plans limit what is stored: 500,
  5,000 or 20,000 reviews.
- The AI reads the first 4,000 characters of a review. If 25 long reviews hold more opinions than fit in one answer, the
  reading stops at that batch each time.
- "Got worse" compares two halves of the period. It does not say why, and people who write reviews are not all buyers.
- Star ratings are shown, but not used to judge opinions.

## Data and privacy

- Stored: the reviews you upload, the opinions found in them, the counts and the findings. Everybody in your organization
  sees all of it. Other customers see none.
- Sent to Anthropic, only when you start one of the two AI tasks: for reading, review ids and texts; for findings, counts
  and quotes with review ids. Ratings are never sent. Names inside a review are not removed.
- Data stays until you delete the set, which removes its reviews, quotes, counts and findings. Backups keep deleted data
  for up to 14 days.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/review_insight_miner/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
