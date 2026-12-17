-- Each sensor authenticates with its own secret token; only the SHA-256 hash is stored.
alter table sensors add column if not exists token_sha256 text;
-- Hide token hashes from the public API.
revoke select (token_sha256) on sensors from anon, authenticated;
