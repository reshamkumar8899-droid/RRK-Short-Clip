import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import toast from "react-hot-toast";
import { ArrowLeft, ArrowRight, Scissors } from "lucide-react";
import { useStore } from "../store/useStore";
import { BRAND } from "../brand";

export default function LoginPage() {
  const navigate = useNavigate();
  const login = useStore((s) => s.login);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      await login(username, password);
      toast.success("Welcome back!");
      navigate("/dashboard");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-paper text-ink2">
      <div className="mx-auto flex min-h-screen max-w-6xl flex-col px-6">
        <header className="flex h-16 items-center justify-between border-b border-rule">
          <Link to="/" className="flex items-center gap-2">
            <span className="grid h-7 w-7 place-items-center rounded-input bg-paper3 border border-rule2">
              <Scissors size={14} className="text-brass" />
            </span>
            <span className="font-display text-xl lowercase text-ink tracking-tight">
              {BRAND.name}
            </span>
          </Link>
          <Link
            to="/"
            className="inline-flex items-center gap-2 text-sm lowercase text-muted hover:text-ink transition-colors"
          >
            <ArrowLeft size={15} /> back to home
          </Link>
        </header>

        <main className="flex flex-1 items-center justify-center py-16">
          <div className="w-full max-w-md">
            <p className="eyebrow mb-4">account · sign in</p>
            <h1 className="font-display text-4xl lowercase text-ink mb-2">welcome back</h1>
            <p className="text-sm text-muted lowercase mb-8">
              sign in to your {BRAND.full} workspace.
            </p>

            <form onSubmit={handleSubmit} className="card p-8 space-y-5">
              <div>
                <label className="eyebrow block mb-2">username</label>
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="admin"
                  autoFocus
                  className="input-field"
                />
              </div>
              <div>
                <label className="eyebrow block mb-2">password</label>
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="admin"
                  className="input-field"
                />
              </div>

              <button type="submit" disabled={loading} className="btn-primary w-full">
                {loading ? "signing in…" : "sign in"}
                {!loading && <ArrowRight size={16} />}
              </button>

              <p className="text-xs text-muted text-center lowercase">
                demo credentials · <span className="readout">admin / admin</span>
              </p>
            </form>

            <p className="mt-6 text-xs text-muted lowercase">
              by signing in you agree to the{" "}
              <Link to="/" className="underline underline-offset-2 hover:text-ink">terms</Link> and{" "}
              <Link to="/" className="underline underline-offset-2 hover:text-ink">privacy policy</Link>.
            </p>
          </div>
        </main>
      </div>
    </div>
  );
}
