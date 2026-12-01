/**
 * Reusable Apereo CAS 2.0 / 3.0 protocol helper shared across CAS-based Chinese universities.
 */

export interface CasValidationResult {
  valid: boolean;
  user?: string;
  attributes: Record<string, string>;
  failureCode?: string;
  failureMessage?: string;
}

export function buildCasLoginUrl(casBaseUrl: string, serviceCallbackUrl: string): string {
  const base = casBaseUrl.replace(/\/+$/, "");
  const qs = new URLSearchParams({ service: serviceCallbackUrl });
  return `${base}/login?${qs.toString()}`;
}

export function parseCasServiceValidateXml(xml: string): CasValidationResult {
  const failureMatch = xml.match(
    /<cas:authenticationFailure(?:\s+code="([^"]*)")?[^>]*>([\s\S]*?)<\/cas:authenticationFailure>/
  );
  if (failureMatch) {
    return {
      valid: false,
      attributes: {},
      failureCode: failureMatch[1] ?? "INVALID_TICKET",
      failureMessage: failureMatch[2].trim(),
    };
  }

  const userMatch = xml.match(/<cas:user>([\s\S]*?)<\/cas:user>/);
  if (!userMatch) {
    return {
      valid: false,
      attributes: {},
      failureCode: "MALFORMED_RESPONSE",
      failureMessage: "Missing <cas:user> in CAS validation XML.",
    };
  }

  const attributes: Record<string, string> = {};
  const attrsBlock = xml.match(/<cas:attributes>([\s\S]*?)<\/cas:attributes>/);
  if (attrsBlock) {
    const tagRegex = /<cas:([A-Za-z0-9_:-]+)>([\s\S]*?)<\/cas:\1>/g;
    let match: RegExpExecArray | null;
    while ((match = tagRegex.exec(attrsBlock[1])) !== null) {
      attributes[match[1]] = match[2].trim();
    }
  }

  return {
    valid: true,
    user: userMatch[1].trim(),
    attributes,
  };
}

export async function validateCasTicket(
  casBaseUrl: string,
  ticket: string,
  serviceCallbackUrl: string,
  validatePath = "/p3/serviceValidate"
): Promise<CasValidationResult> {
  const base = casBaseUrl.replace(/\/+$/, "");
  const qs = new URLSearchParams({ service: serviceCallbackUrl, ticket });
  const resp = await fetch(`${base}${validatePath}?${qs.toString()}`, {
    headers: { Accept: "application/xml, text/xml" },
  });
  const xml = await resp.text();
  if (!resp.ok) {
    return {
      valid: false,
      attributes: {},
      failureCode: `HTTP_${resp.status}`,
      failureMessage: xml.slice(0, 200),
    };
  }
  return parseCasServiceValidateXml(xml);
}
