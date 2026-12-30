import {
    migrateLogbook,
    type DiffDict,
    type DiffNotation,
    type LogbookState,
    type RecordStateAmount,
} from '@valentin.schabschneider/trusty-rex-typescript-fetch-client';

import type { TrustyRex } from './client.js';
import { TrustyRexError, toTrustyRexError } from './errors.js';

export interface LogbookOptions {
    /** Saved with every state. Increase it when the type of the data changes. */
    schemaVersion?: number;
    /** Do not save data that equals the latest state. Defaults to true. */
    skipUnchanged?: boolean;
    /** How diffs name a path: wheels[0].size (dot, default) or root['wheels'][0]['size']. */
    notation?: DiffNotation;
    /** Add the old and new values to diffs, as `changes`. Defaults to false. */
    includeValues?: boolean;
    /**
     * Compare list items that have the same value in this field, for example id,
     * instead of by position.
     */
    matchBy?: string;
}

export interface SaveOptions {
    /** Stored next to the data and not compared, for example who changed it. */
    meta?: Record<string, unknown>;
}

export interface SaveAndReturnOptions extends SaveOptions {
    /** Also return what changed since the previous state. Defaults to false. */
    includeDiff?: boolean;
}

export interface HistoryOptions {
    /** Only the newest states, at most 1000. All by default. */
    limit?: number;
    /** Only states older than the one with this id. */
    before?: string;
}

export interface MigrateOptions {
    /** States that are read and saved per request, at most 1000. Defaults to 100. */
    batchSize?: number;
    /** Converts every state without saving anything. */
    dryRun?: boolean;
}

export interface State<T> {
    id: string;
    /** Key of the record. */
    key: string;
    data: T;
    meta: Record<string, any>;
    schemaVersion: number | null;
    createdAt: Date;
}

export interface SavedState<T> extends State<T> {
    /** Only set with `includeDiff`. Null for the first state. */
    diffToPrevious?: Diff | null;
}

export interface HistoryEntry<T> extends State<T> {
    /** What changed since the previous state, null for the first one. */
    diffToPrevious: Diff | null;
    hash: string;
}

/** Paths that differ between two states. */
export interface Diff {
    valuesChanged: string[];
    typeChanges: string[];
    dictionaryItemAdded: string[];
    dictionaryItemRemoved: string[];
    iterableItemAdded: string[];
    iterableItemRemoved: string[];
    /** All of the above with their values, only set with `includeValues`. */
    changes?: Change[];
}

export interface Change {
    path: string;
    /** Lists are only reported as reordered with `matchBy`. */
    type: 'changed' | 'added' | 'removed' | 'reordered';
    /** Null if it was added. The values of the `matchBy` field if reordered. */
    old: any;
    /** Null if it was removed. The values of the `matchBy` field if reordered. */
    new: any;
}

function toState<T>(state: {
    id?: string;
    key: string;
    data: object;
    meta?: Record<string, any>;
    schemaVersion?: number | null;
    createdAt?: Date;
}): State<T> {
    return {
        id: state.id!,
        key: state.key,
        data: state.data as T,
        meta: state.meta ?? {},
        schemaVersion: state.schemaVersion ?? null,
        createdAt: state.createdAt!,
    };
}

function toDiff(diff: DiffDict): Diff {
    return {
        valuesChanged: diff.valuesChanged ?? [],
        typeChanges: diff.typeChanges ?? [],
        dictionaryItemAdded: diff.dictionaryItemAdded ?? [],
        dictionaryItemRemoved: diff.dictionaryItemRemoved ?? [],
        iterableItemAdded: diff.iterableItemAdded ?? [],
        iterableItemRemoved: diff.iterableItemRemoved ?? [],
        ...(diff.changes && {
            changes: diff.changes.map((change) => ({
                path: change.path,
                type: change.type,
                old: change.old ?? null,
                new: change._new ?? null,
            })),
        }),
    };
}

function isUnknownRecord(error: unknown): boolean {
    return (
        error instanceof TrustyRexError &&
        error.status === 404 &&
        ['Record not found', 'Record state not found'].includes(error.message)
    );
}

/** Keys are part of the path, where these would reach a different address. */
function checkKey(key: string): void {
    if (key === '' || key === '.' || key === '..' || key.includes('/')) {
        throw new TrustyRexError(`"${key}" cannot be used as a key`);
    }
}

export class Logbook<T extends object = any> {
    readonly #client: TrustyRex;
    readonly #schemaVersion: number | undefined;
    readonly #skipUnchanged: boolean;
    /** What every request that returns a diff sends. */
    readonly #diffOptions: {
        notation: DiffNotation;
        includeValues: boolean;
        matchBy: string | undefined;
    };

    /** Use `logbook` of a TrustyRex client instead. */
    constructor(
        client: TrustyRex,
        readonly key: string,
        { 
            schemaVersion,
            skipUnchanged = true,
            notation = 'dot',
            includeValues = false,
            matchBy,
        }: LogbookOptions = {}
    ) {
        checkKey(key);
        this.#client = client;
        this.#schemaVersion = schemaVersion;
        this.#skipUnchanged = skipUnchanged;
        this.#diffOptions = { notation, includeValues, matchBy };
    }

    /**
     * Saves the data in the background. Never throws and never has to be
     * awaited, failures go to the `onError` option of the client.
     */
    send(record: string, data: T, options?: SaveOptions): void {
        this.#client.background({ logbook: this.key, record, data }, () =>
            this.#store(record, data, options)
        );
    }

    /**
     * Saves the data and returns its state. If nothing changed, that is the
     * state that was already stored.
     */
    async save(record: string, data: T, options?: SaveAndReturnOptions): Promise<SavedState<T>> {
        const state =
            (await this.#store(record, data, options)) ??
            (options?.includeDiff ? await this.#latestWithDiff(record) : await this.latest(record));

        if (!state) {
            throw new TrustyRexError(`Record "${record}" was deleted while it was saved`);
        }

        return state;
    }

    /** The latest state of a record, or null if there is none. */
    async latest(record: string): Promise<State<T> | null> {
        try {
            return toState<T>(
                await this.#call(record, (api, keys) =>
                    api.getRecordStateV1LogbookLogbookKeyRecordRecordKeyStateRecordStateIdGet({
                        ...keys,
                        recordStateId: 'latest',
                    })
                )
            );
        } catch (error) {
            if (isUnknownRecord(error)) {
                return null;
            }
            throw error;
        }
    }

    /**
     * The states of a record, oldest first. Empty if there are none. For a long
     * history, set a limit and pass the id of the first state as `before` to get
     * the page before it.
     */
    async history(record: string, { limit, before }: HistoryOptions = {}): Promise<HistoryEntry<T>[]> {
        try {
            const states = await this.#call(record, (api, keys) =>
                api.getRecordStatesV1LogbookLogbookKeyRecordRecordKeyStateGet({
                    ...keys,
                    ...this.#diffOptions,
                    limit,
                    before,
                })
            );

            return states.map((state) => ({
                ...toState<T>(state),
                diffToPrevious: state.diffToPrevious && toDiff(state.diffToPrevious),
                hash: state.hash,
            }));
        } catch (error) {
            // With `before`, it is that state that does not exist
            if (before === undefined && isUnknownRecord(error)) {
                return [];
            }
            throw error;
        }
    }

    /** What changed from one state of a record to another one, by default the latest. */
    async compare(record: string, from: string, to: string = 'latest'): Promise<Diff> {
        return toDiff(
            await this.#call(record, (api, keys) =>
                api.getRecordStateCompareV1LogbookLogbookKeyRecordRecordKeyStateRecordStateIdCompareGet(
                    {
                        ...keys,
                        recordStateId: from,
                        otherRecordStateId: to,
                        ...this.#diffOptions,
                    }
                )
            )
        );
    }

    /** What saving the data would change compared to the latest state. */
    async preview(record: string, data: T): Promise<Diff> {
        return toDiff(
            await this.#call(record, (api, keys) =>
                api.previewDiffV1LogbookLogbookKeyRecordRecordKeyStatePreviewDiffPost({
                    ...keys,
                    previewDiff: { data },
                    ...this.#diffOptions,
                })
            )
        );
    }

    /** The keys of all records and how many states they have. */
    async records(): Promise<RecordStateAmount[]> {
        return this.#wrap(() =>
            this.#client.api.getRecordsV1LogbookLogbookKeyRecordGet({ logbookKey: this.key })
        );
    }

    /**
     * Converts all states with a lower schema version than the one of this
     * logbook, or without one, and returns how many there were. Running it
     * again after a failure continues with the states that are left.
     */
    async migrate(
        convert: (data: any, state: LogbookState) => T | Promise<T>,
        options?: MigrateOptions
    ): Promise<number> {
        const to = this.#schemaVersion;

        if (to === undefined) {
            throw new TrustyRexError('Set the schemaVersion of the logbook to migrate it');
        }

        return this.#wrap(() =>
            migrateLogbook(this.#client.api, this.key, { ...options, to, migrate: convert })
        );
    }

    async #latestWithDiff(record: string): Promise<SavedState<T> | undefined> {
        const [entry] = await this.history(record, { limit: 1 });

        if (!entry) {
            return undefined;
        }

        const { hash, ...state } = entry;
        return state;
    }

    /** Returns null if the data was not saved because nothing changed. */
    async #store(
        record: string,
        data: T,
        { meta, includeDiff }: SaveAndReturnOptions = {}
    ): Promise<SavedState<T> | null> {
        // Copied before the first await, because the caller may go on changing it
        const recordStateCreate = JSON.parse(
            JSON.stringify({ data, meta, schemaVersion: this.#schemaVersion })
        );

        try {
            const saved = await this.#client.enqueue(this.key, record, () =>
                this.#call(record, (api, keys) =>
                    api.createRecordStateV1LogbookLogbookKeyRecordRecordKeyStatePost({
                        ...keys,
                        recordStateCreate,
                        preventNoChanges: this.#skipUnchanged,
                        includeDiff,
                        ...this.#diffOptions,
                    })
                )
            );
            const state = toState<T>(saved);

            return includeDiff
                ? { ...state, diffToPrevious: saved.diffToPrevious ? toDiff(saved.diffToPrevious) : null }
                : state;
        } catch (error) {
            if (error instanceof TrustyRexError && error.status === 406) {
                return null;
            }
            throw error;
        }
    }

    #call<R>(
        record: string,
        request: (
            api: TrustyRex['api'],
            keys: { logbookKey: string; recordKey: string }
        ) => Promise<R>
    ): Promise<R> {
        return this.#wrap(() => {
            checkKey(record);
            return request(this.#client.api, { logbookKey: this.key, recordKey: record });
        });
    }

    async #wrap<R>(request: () => Promise<R>): Promise<R> {
        try {
            return await request();
        } catch (error) {
            throw await toTrustyRexError(error);
        }
    }
}
