# Subscription eligibility for workspace chat

[Issue #21](https://github.com/IanDaBest/open-webui/issues/21) asks whether a
subscription can fund general chat in this third-party workspace. The initial
sample covers three providers. All three are **unverified** for that use.
For #24, keep subscription sign-in unavailable and identify the provider's
API credential option. A supported provider API does not guarantee a built-in
workspace adapter.

## OpenAI · ChatGPT Plus and Pro

[Codex sign-in](https://github.com/openai/codex/blob/a75f23f4b4f7a6b7e55d50451572af5383b1bdc2/README.md)
covers Codex under these plans. It does not establish which models, usage
limits or billing allowances carry over to workspace chat. The
[OpenAI API client](https://github.com/openai/openai-python/blob/feea9da036222246eecef6fcdd8778c57734be6b/README.md)
supports an OpenAI project API key (`OPENAI_API_KEY`). Check project model
access, limits and billing before dispatch. A rate limit error alone cannot
establish remaining subscription quota.

## Anthropic · Claude Pro and Max

The [Claude Code action](https://github.com/anthropics/claude-code-action/blob/a1c1ca95b1c7d4bc259239f197fef687e3c00ebf/docs/setup.md)
documents OAuth for this specific integration. The
[Agent SDK](https://github.com/anthropics/claude-agent-sdk-python/blob/6194733ee06e0a032d1c34afaafe0363d23aeb1e/README.md)
references commercial terms for products serving end users. Neither establishes
a general chat grant, included models, paid usage or quota here. Use an
[Anthropic API key](https://github.com/anthropics/anthropic-sdk-python/blob/d95e7cfb36b3e0096bb969283ec6e069e849c8b1/README.md)
(`ANTHROPIC_API_KEY`) with an authorized API account and check its spend
and rate limits separately.

## Google · Google AI Pro and Ultra

[Gemini CLI quotas](https://github.com/google-gemini/gemini-cli/blob/65067659da4db7a7f354379b7aa118b3cf2b749a/docs/resources/quota-and-pricing.md)
distinguish Google account plan limits from API key free and pay-as-you-go
tiers. The CLI allowance establishes no model entitlement or billing credit
for workspace chat. Use a
[Gemini Developer API key](https://github.com/googleapis/python-genai/blob/a758a472b2173203ebfb2983f292a1f1dbac8d11/README.md)
(`GEMINI_API_KEY`) and check the project's tier and model-specific limits.

## Evidence needed to enable a plan

Recheck current provider terms before implementation. Require an official
third-party authorization flow for the intended client, scope and endpoint,
plus a documented way to determine entitled models, quota boundaries and who
pays for overages. Verify refresh and disconnect with an authorized test
account. Do not collect consumer cookies or import another client's tokens.
For #60, report usage as unavailable when supported telemetry is missing.
Keep local estimates separate. This review used provider-maintained GitHub
documentation. No live accounts or billing endpoints were tested.
