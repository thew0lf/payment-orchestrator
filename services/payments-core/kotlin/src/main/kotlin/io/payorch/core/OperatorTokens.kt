package io.payorch.core

import com.nimbusds.jose.JOSEObjectType
import com.nimbusds.jose.JWSAlgorithm
import com.nimbusds.jose.jwk.source.ImmutableJWKSet
import com.nimbusds.jose.jwk.source.JWKSource
import com.nimbusds.jose.jwk.source.JWKSourceBuilder
import com.nimbusds.jose.proc.DefaultJOSEObjectTypeVerifier
import com.nimbusds.jose.proc.JWSVerificationKeySelector
import com.nimbusds.jose.proc.SecurityContext
import com.nimbusds.jose.jwk.Curve
import com.nimbusds.jose.jwk.ECKey
import com.nimbusds.jose.jwk.JWKSet
import com.nimbusds.jwt.JWTClaimsSet
import com.nimbusds.jwt.proc.DefaultJWTClaimsVerifier
import com.nimbusds.jwt.proc.DefaultJWTProcessor
import org.springframework.stereotype.Component
import java.net.URI
import java.security.KeyFactory
import java.security.interfaces.ECPublicKey
import java.security.spec.X509EncodedKeySpec
import java.time.Duration
import java.util.Base64

/** One trusted issuer of operator tokens: the console BFF (a static key) or an identity provider (JWKS). */
data class OperatorIssuer(
    val issuer: String = "",
    val audience: String = "payorch-core",
    /** Base64 of a PEM public key (EC P-256). */
    val publicKey: String = "",
    val jwksUri: String = "",
    /** The longest lifetime accepted, so a leaked token is short-lived. */
    val maxLifetime: Duration = Duration.ofMinutes(5),
)

/**
 * Verifies operator bearer tokens: ES256 signature from a trusted issuer, the expected audience,
 * expiry, and a lifetime no longer than the issuer allows. Permissions come from the core's own role
 * table, never from the token, so an issuer can name a role but cannot invent permissions.
 */
@Component
class OperatorTokens(props: CoreProperties) {
    private val roles: Map<String, Set<String>> = props.operatorRoles.mapValues { (_, v) -> v.split(" ").filter { it.isNotEmpty() }.toSet() }
    private val processors = props.operatorIssuers.filter { it.issuer.isNotBlank() && (it.publicKey.isNotBlank() || it.jwksUri.isNotBlank()) }.associate { it.issuer to (it to processor(it)) }

    init {
        roles.values.flatten().forEach { require(!it.contains("*")) { "operator roles never carry wildcard permissions" } }
    }

    val enabled get() = processors.isNotEmpty()

    fun verify(token: String): Principal? {
        val issuer = try {
            com.nimbusds.jwt.SignedJWT.parse(token).jwtClaimsSet.issuer
        } catch (_: Exception) {
            return null
        }
        val (cfg, proc) = processors[issuer] ?: return null
        val claims = try {
            proc.process(token, null)
        } catch (_: Exception) {
            return null
        }
        val iat = claims.issueTime?.toInstant() ?: return null
        val exp = claims.expirationTime?.toInstant() ?: return null
        if (Duration.between(iat, exp) > cfg.maxLifetime) return null
        val tenant = claims.getStringClaim("tenant_id")?.takeIf { it.isNotBlank() } ?: return null
        val permissions = roles[claims.getStringClaim("role")] ?: return null
        return Principal(claims.subject, tenant, permissions, "operator")
    }

    /** Base64 of a PEM "PUBLIC KEY" (SubjectPublicKeyInfo) for P-256. */
    private fun publicKey(b64Pem: String): ECPublicKey {
        val pem = String(Base64.getDecoder().decode(b64Pem))
        val der = Base64.getMimeDecoder().decode(pem.substringAfter("-----BEGIN PUBLIC KEY-----").substringBefore("-----END PUBLIC KEY-----"))
        return KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(der)) as ECPublicKey
    }

    private fun processor(cfg: OperatorIssuer): DefaultJWTProcessor<SecurityContext> {
        val source: JWKSource<SecurityContext> = when {
            cfg.jwksUri.isNotBlank() -> JWKSourceBuilder.create<SecurityContext>(URI(cfg.jwksUri).toURL()).build()
            cfg.publicKey.isNotBlank() -> ImmutableJWKSet(JWKSet(ECKey.Builder(Curve.P_256, publicKey(cfg.publicKey)).build()))
            else -> error("operator issuer ${cfg.issuer} needs a public key or a JWKS URI")
        }
        return DefaultJWTProcessor<SecurityContext>().apply {
            jwsTypeVerifier = DefaultJOSEObjectTypeVerifier(JOSEObjectType.JWT)
            jwsKeySelector = JWSVerificationKeySelector(JWSAlgorithm.ES256, source)
            jwtClaimsSetVerifier = DefaultJWTClaimsVerifier(
                cfg.audience,
                JWTClaimsSet.Builder().issuer(cfg.issuer).build(),
                setOf("sub", "iat", "exp", "tenant_id", "role"),
            )
        }
    }
}
