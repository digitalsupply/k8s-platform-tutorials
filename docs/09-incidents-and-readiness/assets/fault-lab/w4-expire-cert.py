#!/usr/bin/env python3
# 生成"过期"版 apiserver-kubelet-client 证书（演练注入用）
# 同主体、ca 签发、notAfter 在过去。crt+key 成对替换。
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import datetime

ca_cert = x509.load_pem_x509_certificate(open("/etc/kubernetes/pki/ca.crt", "rb").read())
ca_key = serialization.load_pem_private_key(open("/etc/kubernetes/pki/ca.key", "rb").read(), password=None)
ca_name = ca_cert.subject

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "kubeadm:cluster-admins"),
    x509.NameAttribute(NameOID.COMMON_NAME, "kube-apiserver-kubelet-client"),
])
cert = (x509.CertificateBuilder()
    .subject_name(name).issuer_name(ca_name)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(datetime.datetime(2020, 1, 1))
    .not_valid_after(datetime.datetime(2020, 1, 2))
    .sign(ca_key, hashes.SHA256()))
open("/tmp/expired.crt", "wb").write(cert.public_bytes(serialization.Encoding.PEM))
open("/tmp/expired.key", "wb").write(key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
    serialization.NoEncryption()))
print("expired cert: notAfter =", cert.not_valid_after)
