import type { Me } from "../auth";

const ROLE_NAMES: Record<Me["role"], string> = {
  clerk: "AP Executive",
  manager: "Finance Manager",
  admin: "Admin",
};

export function Home({ me }: { me: Me }) {
  return (
    <>
      <h1 className="text-2xl font-semibold">Welcome, {me.display_name}</h1>
      <p className="mt-2">Role: {ROLE_NAMES[me.role]}</p>
    </>
  );
}
