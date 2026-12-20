/**
 * Fabric 独立业务身份加载模块。
 *
 * 每个签名实例只加载一个 MSP 身份。
 * 不提供根据请求参数切换证书或私钥的能力。
 */

import {
    createPrivateKey,
    createPublicKey,
    X509Certificate,
    type KeyObject,
} from "node:crypto";

import {
    readdir,
    readFile,
} from "node:fs/promises";

import { join } from "node:path";

import {
    signers,
    type Identity,
    type Signer,
} from "@hyperledger/fabric-gateway";

import {
    FABRIC_MSP_ROLES,
    type FabricIdentityConfig,
    type FabricPrincipal,
} from "../types/fabric";


/**
 * Fabric CA 自定义证书属性扩展 OID。
 */
const FABRIC_ATTRIBUTES_OID = "1.2.3.4.5.6.7.8.1";


/**
 * 单个身份加载后的运行时对象。
 *
 * 不向调用方暴露原始私钥。
 */
export interface LoadedFabricIdentity {

    readonly principal: FabricPrincipal;

    readonly identity: Identity;

    readonly signer: Signer;

    readonly certificate_fingerprint: string;
}


/**
 * 身份加载错误。
 *
 * 不输出证书原文、私钥内容或底层敏感错误信息。
 */
export class FabricIdentityError extends Error {

    public constructor(message: string) {

        super(message);

        this.name = "FabricIdentityError";
    }
}


/**
 * DER 数据元素。
 */
interface DerElement {

    readonly tag: number;

    readonly content: Buffer;

    readonly next_offset: number;
}


/**
 * 读取一个 DER TLV 元素。
 *
 * 用于解析 X.509 证书中的自定义扩展。
 * 不承担完整的 X.509 证书验证职责。
 */
function readDerElement(
    data: Buffer,
    offset: number,
): DerElement {

    if (
        !Number.isSafeInteger(offset) ||
        offset < 0 ||
        offset + 2 > data.length
    ) {

        throw new FabricIdentityError(
            "证书 DER 数据边界无效",
        );
    }

    const tag = data[offset];

    if ((tag & 0x1f) === 0x1f) {

        throw new FabricIdentityError(
            "不支持的 DER 标签格式",
        );
    }

    let cursor = offset + 1;

    const firstLength = data[cursor++];

    let length = 0;

    if ((firstLength & 0x80) === 0) {

        length = firstLength;

    } else {

        const lengthBytes = firstLength & 0x7f;

        if (
            lengthBytes === 0 ||
            lengthBytes > 4 ||
            cursor + lengthBytes > data.length
        ) {

            throw new FabricIdentityError(
                "证书 DER 长度格式无效",
            );
        }

        if (data[cursor] === 0) {

            throw new FabricIdentityError(
                "证书 DER 长度编码无效",
            );
        }

        for (let index = 0; index < lengthBytes; index++) {

            length = length * 256 + data[cursor++];
        }

        if (length < 128) {

            throw new FabricIdentityError(
                "证书 DER 长度编码不规范",
            );
        }
    }

    const end = cursor + length;

    if (end > data.length) {

        throw new FabricIdentityError(
            "证书 DER 元素超出数据边界",
        );
    }

    return {

        tag,

        content: data.subarray(cursor, end),

        next_offset: end,
    };
}


/**
 * 读取 DER 容器中的所有直接子元素。
 */
function readDerChildren(
    data: Buffer,
): DerElement[] {

    const children: DerElement[] = [];

    let offset = 0;

    while (offset < data.length) {

        const element = readDerElement(data, offset);

        children.push(element);

        offset = element.next_offset;
    }

    return children;
}


/**
 * 解码 ASN.1 Object Identifier。
 */
function decodeOid(data: Buffer): string {

    if (data.length === 0) {

        throw new FabricIdentityError(
            "证书扩展 OID 为空",
        );
    }

    const components: bigint[] = [];

    let value = 0n;

    let unfinished = false;

    for (const byte of data) {

        value = value * 128n + BigInt(byte & 0x7f);

        unfinished = (byte & 0x80) !== 0;

        if (!unfinished) {

            components.push(value);

            value = 0n;
        }
    }

    if (unfinished || components.length === 0) {

        throw new FabricIdentityError(
            "证书扩展 OID 编码无效",
        );
    }

    const first = components.shift()!;

    const firstArc =
        first < 40n
            ? 0n
            : first < 80n
                ? 1n
                : 2n;

    const secondArc = first - firstArc * 40n;

    return [
        firstArc,
        secondArc,
        ...components,
    ].map(String).join(".");
}


/**
 * 从 X.509 证书中提取指定扩展。
 *
 * X.509 Certificate
 *   -> TBSCertificate
 *   -> Extensions [3]
 *   -> Extension
 *   -> extnValue OCTET STRING
 */
function findCertificateExtension(
    certificate: X509Certificate,
    expectedOid: string,
): Buffer {

    const raw = certificate.raw;

    const root = readDerElement(raw, 0);

    if (
        root.tag !== 0x30 ||
        root.next_offset !== raw.length
    ) {

        throw new FabricIdentityError(
            "证书 DER 根结构无效",
        );
    }

    const certificateFields = readDerChildren(
        root.content,
    );

    const tbsCertificate = certificateFields[0];

    if (
        !tbsCertificate ||
        tbsCertificate.tag !== 0x30
    ) {

        throw new FabricIdentityError(
            "证书 TBSCertificate 结构无效",
        );
    }

    const tbsFields = readDerChildren(
        tbsCertificate.content,
    );

    const extensionWrappers = tbsFields.filter(
        (element) => element.tag === 0xa3,
    );

    if (extensionWrappers.length !== 1) {

        throw new FabricIdentityError(
            "证书扩展结构不存在或不唯一",
        );
    }

    const wrapper = extensionWrappers[0];

    const extensions = readDerElement(
        wrapper.content,
        0,
    );

    if (
        extensions.tag !== 0x30 ||
        extensions.next_offset !== wrapper.content.length
    ) {

        throw new FabricIdentityError(
            "证书扩展序列无效",
        );
    }

    const matches: Buffer[] = [];

    for (
        const extension of readDerChildren(
            extensions.content,
        )
    ) {

        if (extension.tag !== 0x30) {

            throw new FabricIdentityError(
                "证书扩展元素无效",
            );
        }

        const fields = readDerChildren(
            extension.content,
        );

        if (
            fields.length < 2 ||
            fields.length > 3 ||
            fields[0].tag !== 0x06
        ) {

            throw new FabricIdentityError(
                "证书扩展字段无效",
            );
        }

        const oid = decodeOid(
            fields[0].content,
        );

        if (oid !== expectedOid) {
            continue;
        }

        if (
            fields.length === 3 &&
            fields[1].tag !== 0x01
        ) {

            throw new FabricIdentityError(
                "证书扩展 critical 字段无效",
            );
        }

        const extensionValue = fields[
            fields.length - 1
        ];

        if (extensionValue.tag !== 0x04) {

            throw new FabricIdentityError(
                "证书扩展内容不是 OCTET STRING",
            );
        }

        matches.push(extensionValue.content);
    }

    if (matches.length !== 1) {

        throw new FabricIdentityError(
            "Fabric CA 身份属性扩展不存在或不唯一",
        );
    }

    return matches[0];
}


/**
 * 读取 Fabric CA 写入证书的身份属性。
 */
function readCertificateAttributes(
    certificate: X509Certificate,
): Readonly<Record<string, string>> {

    const extension = findCertificateExtension(
        certificate,
        FABRIC_ATTRIBUTES_OID,
    );

    let parsed: unknown;

    try {

        parsed = JSON.parse(
            extension.toString("utf8"),
        );

    } catch {

        throw new FabricIdentityError(
            "Fabric CA 身份属性不是有效 JSON",
        );
    }

    if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed)
    ) {

        throw new FabricIdentityError(
            "Fabric CA 身份属性结构无效",
        );
    }

    const attrs = (
        parsed as Record<string, unknown>
    ).attrs;

    if (
        typeof attrs !== "object" ||
        attrs === null ||
        Array.isArray(attrs)
    ) {

        throw new FabricIdentityError(
            "证书缺少 Fabric CA attrs 字段",
        );
    }

    const result: Record<string, string> =
        Object.create(null);

    for (
        const [name, value] of Object.entries(attrs)
    ) {

        if (typeof value !== "string") {

            throw new FabricIdentityError(
                "证书身份属性值必须为字符串",
            );
        }

        result[name] = value;
    }

    return Object.freeze(result);
}


/**
 * 从指定目录读取唯一的普通文件。
 *
 * 不自动选择多个证书或私钥中的第一个，
 * 不接受目录中的符号链接或其他非普通文件。
 */
async function readSingleIdentityFile(
    directory: string,
    description: string,
): Promise<Buffer> {

    let entries;

    try {

        entries = await readdir(
            directory,
            { withFileTypes: true },
        );

    } catch {

        throw new FabricIdentityError(
            `无法读取${description}目录`,
        );
    }

    if (
        entries.length !== 1 ||
        !entries[0].isFile()
    ) {

        throw new FabricIdentityError(
            `${description}目录必须包含唯一普通文件`,
        );
    }

    try {

        return await readFile(
            join(directory, entries[0].name),
        );

    } catch {

        throw new FabricIdentityError(
            `无法读取${description}文件`,
        );
    }
}


/**
 * 解析并检查签名证书有效期。
 */
function parseCertificate(
    certificatePem: Buffer,
): X509Certificate {

    let certificate: X509Certificate;

    try {

        certificate = new X509Certificate(
            certificatePem,
        );

    } catch {

        throw new FabricIdentityError(
            "Fabric 签名证书格式无效",
        );
    }

    const validFrom = Date.parse(
        certificate.validFrom,
    );

    const validTo = Date.parse(
        certificate.validTo,
    );

    const now = Date.now();

    if (
        !Number.isFinite(validFrom) ||
        !Number.isFinite(validTo) ||
        now < validFrom ||
        now >= validTo
    ) {

        throw new FabricIdentityError(
            "Fabric 签名证书不在有效期内",
        );
    }

    if (certificate.ca) {

        throw new FabricIdentityError(
            "禁止使用 CA 证书作为业务签名身份",
        );
    }

    return certificate;
}


/**
 * 加载私钥并验证证书与私钥匹配。
 */
function parseAndVerifyPrivateKey(
    privateKeyPem: Buffer,
    certificate: X509Certificate,
): KeyObject {

    let privateKey: KeyObject;

    try {

        privateKey = createPrivateKey(
            privateKeyPem,
        );

    } catch {

        throw new FabricIdentityError(
            "Fabric 签名私钥格式无效",
        );
    }

    if (privateKey.asymmetricKeyType !== "ec") {

        throw new FabricIdentityError(
            "Fabric 业务签名身份必须使用 EC 私钥",
        );
    }

    const privateKeyPublicPart = createPublicKey(
        privateKey,
    ).export({
        type: "spki",
        format: "der",
    });

    const certificatePublicKey =
        certificate.publicKey.export({
            type: "spki",
            format: "der",
        });

    if (
        !privateKeyPublicPart.equals(
            certificatePublicKey,
        )
    ) {

        throw new FabricIdentityError(
            "Fabric 签名证书与私钥不匹配",
        );
    }

    return privateKey;
}


/**
 * 检查配置声明与真实证书属性一致。
 */
function verifyPrincipal(
    config: FabricIdentityConfig,
    certificate: X509Certificate,
): FabricPrincipal {

    const attributes = readCertificateAttributes(
        certificate,
    );

    const actorId =
        attributes["trustagent.actor_id"];

    const role =
        attributes["trustagent.role"];

    if (!actorId || !role) {

        throw new FabricIdentityError(
            "证书缺少 TrustAgent 业务身份属性",
        );
    }

    if (
        actorId !== config.actor_id ||
        role !== config.role
    ) {

        throw new FabricIdentityError(
            "证书业务身份与配置声明不一致",
        );
    }

    if (role === "INITIALIZER") {

        throw new FabricIdentityError(
            "日常签名实例禁止使用初始化身份",
        );
    }

    const allowedRoles: readonly string[] | undefined =
        FABRIC_MSP_ROLES[config.msp_id];

    if (
        !Array.isArray(allowedRoles) ||
        !allowedRoles.includes(role)
    ) {

        throw new FabricIdentityError(
            "证书业务角色与配置 MSP 不匹配",
        );
    }

    return Object.freeze({

        actor_id: actorId,

        role: config.role,

        msp_id: config.msp_id,
    });
}


/**
 * 加载单个 Fabric 业务签名身份。
 *
 * 预期 MSP 目录：
 *
 * msp/
 *   signcerts/
 *     cert.pem
 *   keystore/
 *     <private-key>_sk
 *
 * 不扫描其他业务身份目录。
 */
export async function loadFabricIdentity(
    config: FabricIdentityConfig,
): Promise<LoadedFabricIdentity> {

    if (config.role === "INITIALIZER") {

        throw new FabricIdentityError(
            "日常签名实例禁止加载初始化身份",
        );
    }

    const certificatePem =
        await readSingleIdentityFile(

            join(
                config.identity_dir,
                "signcerts",
            ),

            "签名证书",
        );

    const certificate = parseCertificate(
        certificatePem,
    );

    const principal = verifyPrincipal(
        config,
        certificate,
    );

    const privateKeyPem =
        await readSingleIdentityFile(

            join(
                config.identity_dir,
                "keystore",
            ),

            "签名私钥",
        );

    let privateKey: KeyObject;

    try {

        privateKey = parseAndVerifyPrivateKey(
            privateKeyPem,
            certificate,
        );

    } finally {

        // 尽量减少原始私钥字节在内存中的保留时间。
        privateKeyPem.fill(0);
    }

    const identity: Identity = {

        mspId: principal.msp_id,

        credentials: certificatePem,
    };

    const signer = signers.newPrivateKeySigner(
        privateKey,
    );

    return Object.freeze({

        principal,

        identity: Object.freeze(identity),

        signer,

        certificate_fingerprint:
            certificate.fingerprint256,
    });
}