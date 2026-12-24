# CNSA 2.0 / NIST Level 5 Upgrade Analysis

## Do you need Level 5 for commercial?

**Short answer: No, but you should upgrade anyway.**

CNSA 2.0 is an NSA requirement specifically for **National Security Systems (NSS)** -- classified networks, defense, intelligence. It mandates:

| Algorithm | NIST Level | CNSA 2.0 Deadline |
|-----------|-----------|-------------------|
| ML-KEM-1024 | Level 5 | 2030 |
| ML-DSA-87 | Level 5 | 2025 |

For **commercial federal** (civilian agencies, FedRAMP, non-NSS):

- NIST FIPS 203/204/205 apply -- these allow **Level 3** (ML-KEM-768, ML-DSA-65) as fully compliant
- OMB M-23-02 / NSM-10 require PQC migration but do **not** mandate Level 5

## Why you should still upgrade

### 1. Competitive positioning
American Binary, QuSecure, and SandboxAQ all claim full CNSA 2.0.
If a procurement eval checkbox says "CNSA 2.0 compliant," Level 3 fails that box even for non-NSS buyers.

### 2. Upward market reach
If you ever want DoD/IC contracts (DARPA submissions suggest you do), Level 5 is table stakes.

### 3. Minimal engineering cost
ML-KEM-768 to ML-KEM-1024 is a parameter change in Go's `crypto/mlkem` package.
The Go Cryptographic Module (#5247) already supports ML-KEM-1024.
It is **not** an architecture change.

## Recommendation

Bump to **ML-KEM-1024** and **ML-DSA-87** as a near-term priority.
It costs almost nothing technically but closes the most exploitable gap in every competitive comparison.

## QCrypton Products Requiring This Change

| Product | Component | Current | Target | Change Scope |
|---------|-----------|---------|--------|-------------|
| **QCrypton PQC Engine** | KEM negotiation / TLS interception | ML-KEM-768 (Level 3) | ML-KEM-1024 (Level 5) | Parameter change in Go `crypto/mlkem` |
| **QCrypton PQC Engine** | Signature verification | ML-DSA-65 (Level 3) | ML-DSA-87 (Level 5) | Parameter change in Go `crypto/mldsa` |
| **QCrypton PQC Proxy** | TLS termination / hybrid handshake | ML-KEM-768 | ML-KEM-1024 | Update KEM group in proxy TLS config |
| **QCrypton PQC Proxy** | Certificate signing | ML-DSA-65 | ML-DSA-87 | Update signing algorithm in cert generation |
| **QCrypton PQC VPN Overlay** | WireGuard PQ key exchange | ML-KEM-768 | ML-KEM-1024 | Update KEM in tunnel negotiation |
| **QCrypton PQC VPN Overlay** | Peer authentication | ML-DSA-65 | ML-DSA-87 | Update signature scheme |
| **QCrypton PQC Scanner** | Algorithm classification rules | Level 3 thresholds | Level 5 thresholds | Update detection logic to flag Level 3 as "upgradeable" |
| **QCrypton PQC Scanner Agent** | Appliance algorithm detection | Level 3 baselines | Level 5 baselines | Update analytic rules and workbook thresholds |

## Sentinel Solution Impact

The following Sentinel analytic rules, workbooks, and data connector schemas should be reviewed for hardcoded algorithm references:

- **Analytic Rules**: Any rule that classifies algorithms by security level (e.g., `VulnerableAlgorithmDetected`, `PQCDowngradeDetected`) should recognize ML-KEM-1024 / ML-DSA-87 as the new "compliant" baseline
- **Workbooks**: Posture dashboards should reflect Level 5 as the target compliance state
- **Data Connectors**: Schema tables that store algorithm identifiers need no change (they store what's observed), but DCR transforms that classify compliance status need threshold updates

## References

- [CNSA 2.0 (NSA)](https://media.defense.gov/2022/Sep/07/2003071834/-1/-1/0/CSA_CNSA_2.0_ALGORITHMS_.PDF)
- [NIST FIPS 203 (ML-KEM)](https://csrc.nist.gov/pubs/fips/203/final)
- [NIST FIPS 204 (ML-DSA)](https://csrc.nist.gov/pubs/fips/204/final)
- [OMB M-23-02](https://www.whitehouse.gov/wp-content/uploads/2022/11/M-23-02-M-Memo-on-Migrating-to-Post-Quantum-Cryptography.pdf)
- [Go Cryptographic Module #5247](https://github.com/golang/go/issues/5247)
