# Eva - AI Insurance Support Agent

Eva is a customer support agent for a fictional insurance company, built on the Claude API. She answers questions about car and home insurance using retrieval over real policy PDFs, generates quotes, and remembers who she's talking to across sessions so she can place orders and upgrade policies on a customer's behalf.

This is not a demo that resets every time you refresh the page. Eva knows which customer is logged in, what they already own, and what they told her last week.

## What it does

- Answers coverage questions using RAG over two real insurance policy documents (car and home), not a hardcoded FAQ
- Generates quotes and account actions through Claude tool use. Claude decides when to call a tool, Python executes it against real state
- Remembers customers across sessions. Facts learned in one conversation (a vehicle detail, a plan someone is considering, an alias they use) are available the next time they talk to Eva
- Lets a customer place an order, upgrade an existing policy, or cancel within a cooling-off window, all backed by DynamoDB
- Runs a small eval suite that grades Eva's own responses using Claude as a judge, so prompt changes can be checked against expected behavior instead of eyeballed

## Why it's built this way

A chatbot demo usually stuffs everything into one system prompt: product info, examples, rules, all resent on every single turn. That gets expensive fast and falls apart once you add more than a page or two of policy documents.

Eva splits knowledge into two tiers instead:

- **Behavioral instructions** (guardrails, examples) are small, fixed, and always injected, so Claude never loses its constraints because a retrieval step happened to miss.
- **Product knowledge** is retrieved per query. Policy PDFs are chunked, embedded with Voyage AI, and stored in Pinecone. Only the top 3 relevant chunks for a given question get added to the prompt.

The policy content itself lives in S3, not in the codebase. It's loaded once into memory at process startup, so a hundred concurrent conversations cost one S3 read at boot, not one per message.

Conversation memory follows the same cost discipline. DynamoDB's `list_append` looks cheap but isn't: an update reads the whole item, appends in memory, and writes the whole item back, so cost grows with the size of the conversation, not with the size of the new message. Eva avoids this by writing checkpoints rather than appending every turn:

- Every few turns, older messages get compressed into a running summary and only the summary plus a short tail of raw messages are written.
- Before anything irreversible (placing an order, upgrading a policy), the current state gets written immediately regardless of the turn count.

That keeps the DynamoDB payload bounded no matter how long a conversation runs, at the cost of a small window where a very short session that ends abruptly (browser closed before the first checkpoint) isn't persisted. The mitigation is a low compression threshold and having Eva save concrete facts aggressively rather than relying on the raw transcript.

## Architecture

```
Browser
  |
  v
app.py            Streamlit UI, customer selector, session state
  |
  v
chatbot.py        ChatBot class: retrieval, Claude API calls, tool-use loop
  |
  +--> retriever.py        Voyage query embedding + Pinecone vector search (top 3)
  |
  +--> config.py           system prompt, tool definitions, guardrails
  |        |
  |        v
  |   knowledge_store.py   loads knowledge_base.json from S3 once at startup
  |
  +--> db.py               DynamoDB reads/writes: sessions, policies, orders,
                            quotes, claims, remembered facts, audit log
```

One S3 GET at process startup. Zero S3 calls during a conversation. Knowledge is cached in memory for the life of the process, and Pinecone handles retrieval at query time.

## Memory and account state

Seven DynamoDB tables back the stateful side of Eva: `users`, `policies`, `orders`, `quotes`, `claims`, `conversations`, and `audit_log`, plus a `plans` table acting as the product catalog.

When a customer is selected in the sidebar, `db.get_or_create_session` looks up their most recent session by time gap, not message count. A long-idle session gets compressed into a summary before a new one starts; a recent one just resumes where it left off. Eva is then given five tools backed directly by these tables:

| Tool | What it does |
|---|---|
| `get_user_policies` | Looks up the customer's active policies |
| `place_order` | Creates a new order, tracked against a 14-day cooling-off window |
| `upgrade_policy` | Moves an existing policy to a higher tier |
| `cancel_order` | Cancels an order if still inside the cooling-off window |
| `remember_fact` | Saves any concrete detail worth keeping for next time |

Every write goes through an audit log entry, so an account's history is traceable rather than something Eva has to reconstruct from a chat transcript.

## Eval pipeline

`eval_runner.py` runs Eva against a fixed set of test cases in `dataset.json` and grades each response with Claude acting as judge (guardrail adherence, correct tool use, staying in scope). It calls the exact same `ChatBot.process_user_input()` path the Streamlit app uses, through a minimal state stub, so the eval never drifts from what a real conversation actually does.

## Running it locally

```
pip install -r requirements.txt
cp .env.example .env   # fill in your own keys
```

You'll need your own API keys for Anthropic, Voyage AI, and Pinecone, plus AWS credentials with access to S3 and DynamoDB. See `.env.example` for the full list.

First-time setup (seeds S3 knowledge, chunks the policy PDFs, builds the Pinecone index, and seeds demo DynamoDB tables):

```
python scripts/upload_to_s3.py
python scripts/ingest_pdf.py
python scripts/index_to_pinecone.py
python scripts/seed_dynamodb.py
```

Then start the app:

```
streamlit run app.py
```

Pick a demo customer from the sidebar to start a conversation with account context already loaded.

## Stack

Python, Anthropic Claude (Sonnet for conversation, Haiku as eval grader), Voyage AI embeddings, Pinecone, AWS S3, AWS DynamoDB, Streamlit.
