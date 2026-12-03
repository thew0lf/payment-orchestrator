// Generates the vault's gRPC server from the shared contract. protox compiles the .proto files in
// pure Rust, so no protoc binary is needed on any machine.
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../contracts/proto");
    let file = root.join("payorch/vault/v1/vault.proto");
    println!("cargo:rerun-if-changed={}", root.display());
    let fds = protox::compile([file], [root])?;
    tonic_build::configure()
        .build_client(true)
        .build_server(true)
        .compile_fds(fds)?;
    Ok(())
}
