/**
 * 已认证 HTTP 请求的执行上下文。
 *
 * 所有签名请求的 actor_id 均来自可信认证主体。
 */

import type { IncomingMessage } from "node:http";

import type { GatewayPrincipal } from "../auth/principal";

import {
    assertOperationAllowed,
    type GatewayOperation,
    type LedgerOperation,
} from "../auth/permissions";

import type {
    EvaluateOperation,
    SubmitOperation,
} from "../fabric/contract";

import type { SignerClient } from "../signer/client";

import type { SignerRequest } from "../signer/protocol";

import {
    readIdempotencyKey,
    readJsonBody,
    type HttpJsonObject,
    type ParsedHttpRequest,
} from "./request";

import { GatewayHttpError } from "./errors";


export class HttpRequestContext {

    private bodyPromise:
        Promise<HttpJsonObject> | undefined;


    public constructor(

        public readonly request: IncomingMessage,

        public readonly parsed: ParsedHttpRequest,

        public readonly principal: GatewayPrincipal,

        public readonly params:
            Readonly<Record<string, string>>,

        private readonly client: SignerClient,

        private readonly routeOperation: GatewayOperation,
    ) {}


    public get request_id(): string {

        return this.parsed.request_id;
    }


    public readBody(): Promise<HttpJsonObject> {

        if (!this.bodyPromise) {

            this.bodyPromise = readJsonBody(this.request);
        }

        return this.bodyPromise;
    }


    public getIdempotencyKey(): string {

        return readIdempotencyKey(this.request);
    }


    private async execute(
        request: SignerRequest,
    ): Promise<unknown> {

        // 路由声明的操作必须与实际调用一致。
        if (request.operation !== this.routeOperation) {

            throw new GatewayHttpError("INTERNAL_ERROR");
        }

        assertOperationAllowed(
            this.principal,
            request.operation,
        );

        return this.client.execute(
            this.principal,
            request,
        );
    }


    public async evaluate(

        operation: EvaluateOperation,

        payload: Readonly<Record<string, unknown>>,

    ): Promise<unknown> {

        return this.execute({

            protocol_version: 1,

            request_id: this.request_id,

            actor_id: this.principal.actor_id,

            kind: "EVALUATE",

            operation,

            payload,
        });
    }


    public async ledger(

        operation: LedgerOperation,

        payload: Readonly<Record<string, unknown>>,

    ): Promise<unknown> {

        return this.execute({

            protocol_version: 1,

            request_id: this.request_id,

            actor_id: this.principal.actor_id,

            kind: "LEDGER",

            operation,

            payload,
        });
    }


    public async submit(

        operation: SubmitOperation,

        payload: Readonly<Record<string, unknown>>,

    ): Promise<unknown> {

        return this.execute({

            protocol_version: 1,

            request_id: this.request_id,

            actor_id: this.principal.actor_id,

            kind: "SUBMIT",

            operation,

            payload,

            idempotency_key: this.getIdempotencyKey(),
        });
    }
}