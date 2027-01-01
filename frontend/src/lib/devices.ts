export type SshHost = {
  id: number;
  alias: string;
  host: string;
  port: number;
  username: string;
  auth: "key" | "password";
  has_password: boolean;
  identity_file: string;
  jump: string;
  auto_approve: boolean;
  note: string;
  last_used: string | null;
};
export type SshKey = { name: string; public_key: string };
export type SshOverview = { hosts: SshHost[]; public_key: string; key_path: string; keys: SshKey[] };
export type SshTest = { ok: boolean; kind: string; hint: string; secs: number; detail: string; fingerprints: { type: string; fingerprint: string }[] };
export type AdbDevice = { serial: string; state: string; model: string; product: string; transport: "usb" | "network" };
