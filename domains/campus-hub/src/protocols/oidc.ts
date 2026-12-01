/**
 * Reusable OIDC / OAuth2 protocol helper shared across OIDC-enabled universities.
 */

export interface OidcConfig {
  authorizeUrl: string;
  tokenUrl: string;
  userInfoUrl: string;
  clientId: string;
  clientSecret: string;
  scope?: string;
}

export function buildOidcAuthorizeUrl(cfg: OidcConfig, redirectUri: string, state: string): string {
  const qs = new URLSearchParams({
    response_type: "code",
    client_id: cfg.clientId,
    redirect_uri: redirectUri,
    scope: cfg.scope ?? "openid profile",
    state,
  });
  return `${cfg.authorizeUrl}?${qs.toString()}`;
}

export async function exchangeOidcCodeForUserInfo(
  cfg: OidcConfig,
  code: string,
  redirectUri: string
): Promise<Record<string, unknown>> {
  const tokenResp = await fetch(cfg.tokenUrl, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: redirectUri,
      client_id: cfg.clientId,
      client_secret: cfg.clientSecret,
    }),
  });
  if (!tokenResp.ok) {
    throw new Error(`OIDC token exchange failed (${tokenResp.status})`);
  }
  const tokenJson = (await tokenResp.json()) as { access_token?: string };
  if (!tokenJson.access_token) {
    throw new Error("OIDC token response missing access_token.");
  }

  const userResp = await fetch(cfg.userInfoUrl, {
    headers: {
      Authorization: `Bearer ${tokenJson.access_token}`,
      Accept: "application/json",
    },
  });
  if (!userResp.ok) {
    throw new Error(`OIDC userinfo request failed (${userResp.status})`);
  }
  return (await userResp.json()) as Record<string, unknown>;
}
