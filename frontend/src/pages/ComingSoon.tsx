import { Card } from "../components/ui";

export default function ComingSoon({ title, phase, items }: { title: string; phase: string; items: string[] }) {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
      <Card title={`Planned for ${phase}`}>
        <p className="mb-3 text-sm text-slate-600">This section isn't built yet. It will include:</p>
        <ul className="list-inside list-disc space-y-1 text-sm text-slate-500">
          {items.map((i) => (
            <li key={i}>{i}</li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
