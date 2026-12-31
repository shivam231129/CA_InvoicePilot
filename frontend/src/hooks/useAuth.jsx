import { createContext, useContext, useEffect, useState } from "react";
import { api, setSignedOutHandler } from "../services/api.js";

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(undefined); // undefined while checking, null when signed out
  const [problem, setProblem] = useState("");

  useEffect(() => {
    setSignedOutHandler(() => setUser(null));
    api.get("/auth/me").then(setUser, (error) => {
      if (error.status !== 401) setProblem(error.message);
      setUser(null);
    });
  }, []);

  async function signOut() {
    await api.post("/auth/logout");
    setUser(null);
  }

  const canReview = user?.role === "admin" || user?.role === "manager";
  return (
    <AuthContext value={{ user, setUser, signOut, canReview, isAdmin: user?.role === "admin", problem }}>
      {children}
    </AuthContext>
  );
}
