import {
    Configuration,
    LogbookApi,
    type FetchAPI,
} from '@valentin.schabschneider/trusty-rex-typescript-fetch-client';

import { TrustyRexError } from './errors.js';
import { createFetch } from './fetch.js';
import { Logbook, type LogbookOptions } from './logbook.js';

/** What `send` could not deliver. */
export interface FailedSend {
    logbook: string;
    record: string;
    data: object;
}

export interface TrustyRexOptions {
    /** Where Trusty Rex runs, for example http://localhost:8000. */
    url: string;
    apiKey?: string;
    /** Time limit of a single attempt. Defaults to 10 seconds. */
    timeoutMs?: number;
    /** Attempts after the first one failed. Defaults to 3. */
    retries?: number;
    /** Called when `send` gives up. Logs the error by default. */
    onError?: (error: unknown, failed: FailedSend) => void;
    /** How many `send` calls may wait at once, further ones fail. Defaults to 1000. */
    maxPending?: number;
    /** Replaces the global fetch. */
    fetch?: FetchAPI;
}

function logError(error: unknown, { logbook, record }: FailedSend) {
    console.error(`Trusty Rex did not save record "${record}" of logbook "${logbook}":`, error);
}

export class TrustyRex {
    /** The generated client, for everything that has no shortcut here. */
    readonly api: LogbookApi;

    readonly #onError: NonNullable<TrustyRexOptions['onError']>;
    readonly #maxPending: number;
    readonly #queues = new Map<string, Promise<unknown>>();
    readonly #pending = new Set<Promise<void>>();

    constructor({
        url,
        apiKey,
        timeoutMs = 10_000,
        retries = 3,
        onError = logError,
        maxPending = 1000,
        fetch: fetchApi = (input, init) => fetch(input, init),
    }: TrustyRexOptions) {
        this.api = new LogbookApi(
            new Configuration({
                basePath: url.replace(/\/+$/, ''),
                apiKey,
                fetchApi: createFetch(fetchApi, { timeoutMs, retries }),
            })
        );
        this.#onError = onError;
        this.#maxPending = maxPending;
    }

    /** A logbook whose records contain data of type T. */
    logbook<T extends object = any>(key: string, options?: LogbookOptions): Logbook<T> {
        return new Logbook<T>(this, key, options);
    }

    /**
     * Waits until everything passed to `send` is saved or given up, for example
     * before the process exits. Returns false if that takes longer than the
     * given time.
     */
    async flush(timeoutMs?: number): Promise<boolean> {
        const done = (async () => {
            while (this.#pending.size > 0) {
                await Promise.all(this.#pending);
            }
            return true;
        })();

        if (timeoutMs === undefined) {
            return done;
        }

        let timer: NodeJS.Timeout | undefined;
        const timeout = new Promise<boolean>((resolve) => {
            timer = setTimeout(() => resolve(false), timeoutMs);
        });

        return Promise.race([done, timeout]).finally(() => clearTimeout(timer));
    }

    /**
     * Runs one task per record at a time. The server orders states by when they
     * arrive, so a retry must not be overtaken by the next state.
     * @internal
     */
    enqueue<R>(logbook: string, record: string, task: () => Promise<R>): Promise<R> {
        const key = JSON.stringify([logbook, record]);
        const result = (this.#queues.get(key) ?? Promise.resolve()).then(task);
        const settled = result
            .catch(() => {})
            .then(() => {
                if (this.#queues.get(key) === settled) {
                    this.#queues.delete(key);
                }
            });
        this.#queues.set(key, settled);

        return result;
    }

    /**
     * Runs a task in the background and never throws.
     * @internal
     */
    background(failed: FailedSend, task: () => Promise<unknown>): void {
        const report = (error: unknown) => {
            try {
                this.#onError(error, failed);
            } catch (handlerError) {
                console.error('The onError handler of Trusty Rex failed:', handlerError);
            }
        };

        if (this.#pending.size >= this.#maxPending) {
            report(new TrustyRexError(`More than ${this.#maxPending} states are waiting to be sent`));
            return;
        }

        const pending = (async () => {
            try {
                await task();
            } catch (error) {
                report(error);
            }
        })().finally(() => this.#pending.delete(pending));
        this.#pending.add(pending);
    }
}
