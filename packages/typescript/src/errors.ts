import {
    FetchError,
    ResponseError,
} from '@valentin.schabschneider/trusty-rex-typescript-fetch-client';

export class TrustyRexError extends Error {
    override name = 'TrustyRexError';

    constructor(
        message: string,
        /** HTTP status of the response, undefined if there was none. */
        readonly status?: number,
        options?: ErrorOptions
    ) {
        super(message, options);
    }
}

function describe(cause: unknown): string {
    if (!(cause instanceof Error)) {
        return String(cause);
    }
    // Node only says "fetch failed" and keeps the reason in the cause
    return cause.cause instanceof Error
        ? `${cause.message}: ${cause.cause.message || (cause.cause as NodeJS.ErrnoException).code}`
        : cause.message;
}

/** Turns the errors of the generated client into ones that say what happened. */
export async function toTrustyRexError(error: unknown): Promise<unknown> {
    if (error instanceof ResponseError) {
        const { status } = error.response;
        const body = await error.response.text().catch(() => '');
        let detail: unknown;

        try {
            detail = JSON.parse(body).detail;
        } catch {
            // Not from Trusty Rex, probably from a proxy in front of it
        }

        const message =
            typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `HTTP ${status}`;
        return new TrustyRexError(message, status, { cause: error });
    }

    if (error instanceof FetchError) {
        return new TrustyRexError(
            `Trusty Rex could not be reached: ${describe(error.cause)}`,
            undefined,
            { cause: error.cause }
        );
    }

    if (error instanceof SyntaxError) {
        return new TrustyRexError('The response is not from Trusty Rex, check the url', undefined, {
            cause: error,
        });
    }

    return error;
}
