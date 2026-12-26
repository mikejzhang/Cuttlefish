import { Link, NavLink, Outlet } from "react-router";

import { ApiError } from "../api";
import { useMe } from "../me";
import { SignedOut } from "../pages/SignedOut";
import { PauseBanner, PauseToggle } from "./Pipeline";

/** The page frame. Every page needs a signed-in user, so it is checked here once. */
export function Layout() {
  const me = useMe();

  if (me.isPending) return <p className="page">Loading…</p>;
  if (me.error instanceof ApiError && me.error.status === 401) return <SignedOut />;
  if (me.isError) return <p className="page error">Couldn't reach Cuttlefish: {me.error.message}</p>;

  return (
    <>
      <header className="site-header">
        <Link to="/" className="brand">
          Cuttlefish
        </Link>
        <nav>
          <NavLink to="/" end>
            Tickets
          </NavLink>
          <NavLink to="/new">Report a bug</NavLink>
        </nav>
        <span className="who">
          {me.data.role === "owner" && <PauseToggle />}
          {me.data.name}
          {me.data.role === "owner" && <span className="tag">Owner</span>}
        </span>
      </header>
      <PauseBanner />
      <main className="page">
        <Outlet />
      </main>
    </>
  );
}
