/** Runs once when the server starts, before any request: secrets mounted as files fill the environment. */
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { loadSecretFiles } = await import("./lib/server/secret-files");
    loadSecretFiles();
  }
}
