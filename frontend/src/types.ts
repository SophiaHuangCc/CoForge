export type Person = { id: string; name: string };
export type Workspace = { id: string; name: string; description: string };
export type Member = {
  user_id: string;
  name: string;
  role: "owner" | "member";
};
