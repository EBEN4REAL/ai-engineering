# Billing integration plan

Eligibility reviewed 11 December 2026 for a Nigerian founder intending to sell
software internationally. No provider has been selected, contacted, provisioned or
activated. No live API key, payment route, checkout or subscription collection is
implemented. Country support is preliminary eligibility, not account approval.

## Provider eligibility and shortlist

| Candidate | Verified public position | Decision / outstanding verification |
|---|---|---|
| Paystack | Nigerian businesses can request international card acceptance after activation/compliance. Subscriptions support cards and Nigeria direct debit, with monthly/annual plan intervals. Default international settlement is local currency; currency/account eligibility varies. | Practical Nigerian payment-gateway candidate. Verify this founder/entity's KYC, SaaS/AI acceptance, international recurring cards, settlement account/currency, fees, FX, disputes and limits before selection. |
| Paddle | Supports software suppliers except its published unsupported-country list; Nigeria is not on that list at review. Paddle presents a merchant-of-record service for SaaS. | Candidate for international software sales, subject to explicit business/product approval, identity verification and Nigerian payout eligibility. Do not infer approval of AI footage/credit products merely from country support. |
| Flutterwave | Official coverage includes Nigerian collections; its payment plans support recurring card payments. | Alternative gateway candidate. Verify Nigerian merchant activation, supported recurring currencies/card countries, settlements, FX, reserves and current product approval. |
| Direct Stripe | Stripe's global page labels Nigeria “Extended network” and links to Paystack. | This does not establish access to a direct Stripe account or Stripe Billing. Do not build around assumed eligibility. A foreign entity would introduce separate registration, banking, compliance and cost questions; none is proposed or created here. |

Sources: [Paystack international activation and settlement](https://support.paystack.com/en/articles/2130690),
[Paystack subscription capabilities](https://paystack.com/docs/payments/subscriptions/),
[Paddle supplier countries](https://www.paddle.com/help/start/intro-to-paddle/which-countries-are-supported-by-paddle),
[Flutterwave coverage](https://developer.flutterwave.com/docs/coverage),
[Flutterwave payment plans](https://www.flutterwave.com/ng/support/my-account/creating-and-cancelling-payment-plans),
[Stripe global availability](https://stripe.com/global).

These sources describe different services: a payment gateway and a merchant of
record are not interchangeable tax/contract arrangements. Obtain the provider's
actual terms for this legal entity, product and payouts. No tax or jurisdictional
conclusion is inferred from a marketing country list. Current processing fees are
not embedded in code; enter verified dated quotes into the financial pricing
registry before financial projections or funded public production.

## Implemented payment boundary

`production/billing.py` defines a `PaymentProvider` with:

```python
verify_webhook(raw_body: bytes, headers: dict) -> PaymentEvent
reconcile(object_id: str) -> ReconciledPayment
```

`PaymentEvent` contains provider event/customer/object identity and event kind.
`ReconciledPayment` supplies canonical customer/object identity, monotonic revision,
status, sandbox flag and verified facts. A real adapter must verify its provider's
actual signature scheme and map provider-specific state/version semantics. Local
timestamps or event arrival order are not substitutes for canonical ordering.

`SandboxPayments` implements a deliberately private test HMAC format with timestamp
binding and a five-minute tolerance. It is **not** a Paystack/Paddle/Flutterwave or
Stripe-compatible signature implementation. `BillingInbox` rejects non-sandbox
adapters/events, and there is no HTTP webhook route. The default plan registry is
empty. This architecture cannot accidentally begin charging a card.

## Secure delivery and reconciliation

1. Bound raw body size, verify the exact raw bytes with the chosen provider's
   documented signature and current signing secret, check mode and applicable
   timestamp/replay rules, then normalize a minimal event. Avoid storing card data,
   addresses, entire provider payloads or credentials in the production engine.
2. Persist `(provider, event_id)` plus raw-body digest and normalized metadata.
   Duplicate delivery is harmless. Reusing an ID with changed content conflicts.
   A future HTTP adapter should acknowledge a valid durably persisted event quickly;
   processing and retries occur from the inbox.
3. Resolve the provider customer through a trusted tenant binding established by
   authorized onboarding. Webhook metadata/customer-provided tenant IDs never choose
   an account. Customer and canonical object ownership cannot silently move tenants.
4. Fetch canonical payment/subscription state using the trusted provider adapter.
   Match customer/object/mode, paid amount and currency, expected product/price,
   invoice/payment identity and effective funded period before awarding anything.
   The current test inbox verifies identity/mode/version; the injected handler owns
   amount/currency/catalog checks and defaults to no handler/no grant.
5. Within one local transaction, ignore stale revisions, reject changed equal
   revisions, apply a validated grant or lifecycle transition, persist canonical
   version and acknowledge the event. Crash/failure rolls back the entire effect.
   Handlers must use the supplied database transaction and stable references;
   they must not perform a network call or open another write transaction inside it.
6. Reconcile missed deliveries with canonical provider records/invoices. Keep a
   reconciliation cursor, last verified status, audit reference and unresolved
   mismatch queue before enabling live billing. Provider outages cannot optimistically
   grant credit. Unknown payments do not become “paid” after a timeout.

The sandbox tests cover forged/live events, event mutation, duplicates, concurrent
processing, effect rollback, missing customer bindings and delayed revisions.
Provider-specific sandbox end-to-end tests are deferred until a provider is
eligible and selected; no cloud account is needed for today's tests.

Provider signature guidance must be revisited when implementing an adapter. For
example, [Paystack's current webhook documentation](https://paystack.com/docs/payments/webhooks/)
distinguishes its signing-secret header from a legacy secret-key HMAC header.
Copying a generic HMAC example without verifying the merchant's actual scheme
would not satisfy this interface's security contract.

## Commercial lifecycle policies

Monthly/annual prices and provider price IDs will be versioned configuration,
separate from production cost rates and allowance units. A successful verified
invoice activates/extends a funded period and grants its configured cycle once.
Annual payment need not grant a year's usage immediately; allowance windows remain
explicit. Top-ups need unique verified payment references and an expiry policy.

Upgrades require a canonical effective revision and explicit prorated/delta credit
policy. Downgrades take effect at their promised boundary; an event arriving early
does not immediately erase funded allowances. Failed payment/past-due/unpaid/expired
states block new production under the conservative foundation policy. Cancellation
at period end leaves the paid window usable until expiry; immediate cancellation
blocks new execution. Generated customer assets remain governed by authorization,
retention and lawful refund terms rather than being deleted as a payment retry.

Cash refunds, chargebacks and customer credit restoration are separate decisions.
Never refund an uncertain provider production charge or repeatedly replenish a
failed package automatically. See [SUBSCRIPTION_AND_USAGE_MODEL.md](SUBSCRIPTION_AND_USAGE_MODEL.md)
for the implemented restoration bounds and audit trail.

## Private-beta sequence

Confirm entity/product eligibility, payouts and real economics; select one provider;
implement its sandbox adapter and canonical catalog validation; test paid/failure/
renewal/cancellation/refund/dispute/order/replay cases; integrate minimal verified
identity and checkout; reconcile sandbox statements; then make an explicit later
decision about live billing. This change does not implement that checkout/account
management interface or claim approval for any payment processor.
