import type { FetchAPI } from '@valentin.schabschneider/trusty-rex-typescript-fetch-client';

const RETRIED_STATUS = new Set([408, 429, 500, 502, 503, 504]);
const STATUS_WITHOUT_BODY = new Set([204, 205, 304]);

/**
 * A lost response does not tell whether the state was saved. Asking the server
 * to skip unchanged data keeps a retry from saving the same state twice.
 */
function retryUrl(url: string, method: string | undefined): string {
    const parsed = new URL(url);

    if (method === 'POST' && parsed.pathname.endsWith('/state')) {
        parsed.searchParams.set('prevent_no_changes', 'true');
    }

    return parsed.href;
}

export function createFetch(
    fetchApi: FetchAPI,
    { timeoutMs, retries }: { timeoutMs: number; retries: number }
): FetchAPI {
    async function attempt(url: string, init?: RequestInit): Promise<Response> {
        const response = await fetchApi(url, { ...init, signal: AbortSignal.timeout(timeoutMs) });
        // Reads the body here, so that the timeout and the retries include it
        const body = await response.arrayBuffer();

        return new Response(STATUS_WITHOUT_BODY.has(response.status) ? null : body, response);
    }

    return async (input, init) => {
        const url = String(input);
        // Repeating a deletion that went through would fail with "not found"
        const attempts = init?.method === 'DELETE' ? 1 : retries + 1;

        for (let i = 1; ; i++) {
            try {
                const response = await attempt(i === 1 ? url : retryUrl(url, init?.method), init);

                if (i >= attempts || !RETRIED_STATUS.has(response.status)) {
                    return response;
                }
            } catch (error) {
                if (i >= attempts) {
                    throw error;
                }
            }

            // Randomized, so that not every process comes back at the same moment
            const delay = 500 * 2 ** (i - 1) * (0.5 + Math.random() / 2);
            await new Promise((resolve) => setTimeout(resolve, delay));
        }
    };
}
