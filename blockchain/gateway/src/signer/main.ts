/**
 * 独立签名实例启动入口。
 *
 * 启动方式：
 * node dist/signer/main.js
 *
 * 只读取当前进程环境变量，
 * 不自动加载项目根目录的完整 .env。
 */

import {
    readSignerRuntimeConfig,
} from "./config";

import {
    openFabricConnection,
} from "../fabric/connection";

import {
    getCallerMsp,
} from "../fabric/evaluate";

import {
    TransactionStore,
} from "../storage/transaction-store";

import {
    SignerDispatcher,
} from "./dispatcher";

import {
    createSignerServer,
} from "./server";


async function main(): Promise<void> {

    const config =
        readSignerRuntimeConfig();

    const connection =
        await openFabricConnection(
            config.fabric,
        );

    try {

        // 使用真实 Fabric 查询验证签名实例身份。
        await getCallerMsp(connection);

        const store =
            new TransactionStore(

                config.storage_dir,

                config.principal,
            );

        await store.initialize();

        // 启动时检查已有记录是否完整。
        // 未完成记录保留，后续按请求恢复。
        const unresolved =
            await store.listUnresolved();

        const dispatcher =
            new SignerDispatcher(

                config.principal,

                connection,

                store,
            );

        const server =
            createSignerServer(

                config,

                dispatcher,
            );

        await new Promise<void>(

            (resolve, reject) => {

                server.once("error", reject);

                server.listen(

                    config.port,

                    config.host,

                    () => {

                        server.removeListener(
                            "error",
                            reject,
                        );

                        resolve();
                    },
                );
            },
        );

        console.log(

            `Signer ${config.principal.signer_id} ready ` +

            `on ${config.host}:${config.port}; ` +

            `unresolved transactions: ${unresolved.length}`,
        );

        let stopping = false;

        const shutdown = async () => {

            if (stopping) {

                return;
            }

            stopping = true;

            const timeout =
                setTimeout(() => {

                    connection.close();

                    process.exit(1);

                }, 75_000);

            timeout.unref();

            try {

                await new Promise<void>(

                    (resolve, reject) => {

                        server.close(error => {

                            if (error) {

                                reject(error);

                            } else {

                                resolve();
                            }
                        });

                        server.closeIdleConnections();
                    },
                );

                await dispatcher.drain();

            } finally {

                clearTimeout(timeout);

                connection.close();
            }
        };

        process.once("SIGINT", () => {

            void shutdown().catch(() => {

                process.exitCode = 1;
            });
        });

        process.once("SIGTERM", () => {

            void shutdown().catch(() => {

                process.exitCode = 1;
            });
        });

    } catch (error) {

        connection.close();

        throw error;
    }
}


main().catch(() => {

    // 不打印可能包含敏感路径或凭证的原始异常。
    console.error(
        "Signer startup failed",
    );

    process.exitCode = 1;
});