#!/usr/bin/env python3
# 手动 renew apiserver-kubelet-client（kubeadm certs renew 的 ExtKeyUsage bug 绕行）
# ca 签发 + 正常日期（+365d）+ clientAuth 扩展（kubeadm 缺的 ExtKeyUsage）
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
now = datetime.datetime.utcnow()
CLIENT_AUTH = x509.ObjectIdentifier("1.3.6.1.5.5.7.3.2")   # clientAuth
cert = (x509.CertificateBuilder()
    .subject_name(name).issuer_name(ca_name)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now)
    .not_valid_after(now + datetime.timedelta(days=365))
    .add_extension(x509.ExtendedKeyUsage([CLIENT_AUTH]), critical=False)
    .sign(ca_key, hashes.SHA256()))
open("/etc/kubernetes/pki/apiserver-kubelet-client.crt", "wb").write(
    cert.public_bytes(serialization.Encoding.PEM))
open("/etc/kubernetes/pki/apiserver-kubelet-client.key", "wb").write(
    key.private_bytes(serialization.Encoding.PEM,
                      serialization.PrivateFormat.TraditionalOpenSSL,
                      serialization.NoEncryption()))
print("renewed: notAfter =", cert.not_valid_after)
