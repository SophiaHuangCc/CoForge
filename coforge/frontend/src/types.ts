export type Person = { id: string; name: string };
export type Workspace = { id: string; name: string; description: string };
export type Member = {
  user_id: string;
  name: string;
  role: "owner" | "admin" | "member";
};

export function canManageProject(role?: Member["role"]) {
  return role === "owner" || role === "admin";
}
