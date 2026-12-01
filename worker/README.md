# SnowLine lodging service

SnowLine's **See places** list gets real hotels and vacation rentals from Google Hotels through
[SerpApi](https://serpapi.com/). SerpApi needs a private key, which can't sit in a public web page,
so this small [Cloudflare Worker](https://workers.cloudflare.com/) holds the key and passes searches
through. Both services have free plans:

- **SerpApi free plan:** 250 searches a month. Each new lodging search in the app uses one; the same
  search again within 6 hours is answered from the Worker's cache and is free.
- **Cloudflare Workers free plan:** far more requests than one person will use.

## Set it up (about 10 minutes, easiest on a computer)

1. **Get a SerpApi key.** Sign up at https://serpapi.com/users/sign_up (free plan), then copy
   your private API key from https://serpapi.com/manage-api-key. Don't paste it into chats or the app.
2. **Create the Worker.** Sign up or log in at https://dash.cloudflare.com, open
   **Workers & Pages → Create → Create Worker** (start from "Hello World"), name it
   `snowline-lodging`, and tap **Deploy**.
3. **Add the code.** Tap **Edit code**, delete everything in the editor, paste the contents of
   [`lodging.js`](https://raw.githubusercontent.com/mrzyglodb-ui/snowline/main/worker/lodging.js),
   and tap **Deploy**.
4. **Add your key as a secret.** In the Worker, open **Settings → Variables and Secrets → Add**,
   choose type **Secret**, name it `SERPAPI_KEY`, paste your SerpApi key as the value, and **Deploy**.
5. **Copy the Worker's address**, which looks like
   `https://snowline-lodging.<your-subdomain>.workers.dev`, and put it in `DEFAULT_LODGING_API`
   near the end of `index.html` (or ask Claude to).

The Worker only answers requests from the SnowLine app's web addresses (`ALLOWED_ORIGINS` in
`lodging.js`), so other websites can't use up your searches.
