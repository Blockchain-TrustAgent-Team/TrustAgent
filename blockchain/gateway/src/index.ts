/**
 * TrustAgent Gateway Router 启动入口。
 *
 * 不持有 Fabric 私钥。
 */

import { loadProjectEnvironment } from "./config";

import { readGatewayRuntimeConfig } from "./gateway-config";

import { GatewayRouter } from "./http/router";

import { createGatewayServer } from "./http/server";

import { SignerClient } from "./signer/client";

import { registerLedgerRoutes } from "./routes/ledger";
import { registerAgentRoutes } from "./routes/agents";
import { registerOrderRoutes } from "./routes/orders";
import { registerEvidenceRoutes } from "./routes/evidence";
import { registerReviewRoutes } from "./routes/reviews";
import { registerRecoveryRoutes } from "./routes/recovery";


async function main(): Promise<void> {

    // 保留宿主机开发环境的 .env 加载方式。
    // Docker Router 不挂载完整项目 .env。
    loadProjectEnvironment();

    const config = readGatewayRuntimeConfig();

    const router = new GatewayRouter();

    registerLedgerRoutes(router);
    registerAgentRoutes(router);
    registerOrderRoutes(router);
    registerEvidenceRoutes(router);
    registerReviewRoutes(router);
    registerRecoveryRoutes(router);

    const signerClient = new SignerClient(

        config.signerRoutes,

        config.signerTimeoutMs,
    );

    const server = createGatewayServer({

        authenticator: config.authenticator,

        signerClient,

        router,
    });

    await new Promise<void>((resolve, reject) => {

        server.once("error", reject);

        server.listen(

            config.http.port,

            config.http.host,

            () => {

                server.removeListener("error", reject);

                resolve();
            },
        );
    });

    console.log(

        `Gateway listening on ` +
        `${config.http.host}:${config.http.port}`,
    );

    console.log(

        `Registered API routes: ${router.listRoutes().length}`,
    );

    let stopping = false;

    const shutdown = () => {

        if (stopping) {

            return;
        }

        stopping = true;

        const timer = setTimeout(() => {

            server.closeAllConnections();

            process.exit(1);

        }, 30_000);

        timer.unref();

        server.close(error => {

            clearTimeout(timer);

            if (error) {

                process.exitCode = 1;
            }
        });

        server.closeIdleConnections();
    };

    process.once("SIGINT", shutdown);

    process.once("SIGTERM", shutdown);
}


main().catch(() => {

    console.error(

        "Gateway startup failed. " +
        "Check HTTP, actor token and signer route configuration.",
    );

    process.exitCode = 1;
});