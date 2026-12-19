/**
 * Gateway HTTP 路由注册与匹配。
 */

import type { ServerResponse } from "node:http";
import type { GatewayOperation } from "../auth/permissions";
import type { HttpRequestContext } from "./context";

import { GatewayHttpError } from "./errors";


export type RouteMethod =
    "GET" | "POST" | "PATCH";


export interface GatewayRoute {

    readonly method: RouteMethod;

    readonly path: string;

    readonly operation: GatewayOperation;

    readonly handler: (
        context: HttpRequestContext,
        response: ServerResponse,
    ) => Promise<void>;
}


export interface MatchedRoute {

    readonly route: GatewayRoute;

    readonly params: Readonly<Record<string, string>>;
}


interface RegisteredRoute {

    readonly route: GatewayRoute;

    readonly segments: readonly string[];

    readonly static_count: number;
}


export class GatewayRouter {

    private readonly routes: RegisteredRoute[] = [];


    public register(route: GatewayRoute): void {

        if (
            !route.path.startsWith("/api/v1/") ||
            route.path.endsWith("/") ||
            route.path.includes("//")
        ) {

            throw new Error("Invalid route path");
        }

        const segments = route.path.slice(1).split("/");

        const parameterNames = new Set<string>();

        for (const segment of segments) {

            if (segment.startsWith(":")) {

                const name = segment.slice(1);

                if (
                    !/^[a-z][a-z0-9_]*$/.test(name) ||
                    parameterNames.has(name) ||
                    ["constructor", "prototype", "__proto__"].includes(name)
                ) {

                    throw new Error("Invalid route parameter");
                }

                parameterNames.add(name);

            } else if (!/^[a-zA-Z0-9_.-]+$/.test(segment)) {

                throw new Error("Invalid static route segment");
            }
        }

        const duplicate = this.routes.some(existing => {

            if (
                existing.route.method !== route.method ||
                existing.segments.length !== segments.length
            ) {

                return false;
            }

            return existing.segments.every((segment, index) => {

                const other = segments[index];

                return (
                    segment === other ||
                    (
                        segment.startsWith(":") &&
                        other.startsWith(":")
                    )
                );
            });
        });

        if (duplicate) {

            throw new Error("Duplicate route registration");
        }

        this.routes.push({

            route: Object.freeze({ ...route }),

            segments,

            static_count: segments.filter(
                segment => !segment.startsWith(":"),
            ).length,
        });

        // 固定路径优先于参数路径。
        this.routes.sort(
            (left, right) =>
                right.static_count - left.static_count,
        );
    }


    public match(
        method: string,
        pathname: string,
    ): MatchedRoute {

        const segments = pathname.slice(1).split("/");

        let pathMatched = false;

        for (const entry of this.routes) {

            if (entry.segments.length !== segments.length) {

                continue;
            }

            const params: Record<string, string> =
                Object.create(null);

            let matched = true;

            for (
                let index = 0;
                index < segments.length;
                index++
            ) {

                const expected = entry.segments[index];

                const actual = segments[index];

                if (expected.startsWith(":")) {

                    if (actual.length === 0) {

                        matched = false;

                        break;
                    }

                    params[expected.slice(1)] = actual;

                } else if (expected !== actual) {

                    matched = false;

                    break;
                }
            }

            if (!matched) {

                continue;
            }

            pathMatched = true;

            if (entry.route.method !== method) {

                continue;
            }

            return {

                route: entry.route,

                params: Object.freeze(params),
            };
        }

        throw new GatewayHttpError(

            pathMatched
                ? "METHOD_NOT_ALLOWED"
                : "NOT_FOUND",
        );
    }


    public listRoutes(): readonly {

        method: RouteMethod;

        path: string;

        operation: GatewayOperation;

    }[] {

        return this.routes.map(({ route }) => ({

            method: route.method,

            path: route.path,

            operation: route.operation,
        }));
    }
}