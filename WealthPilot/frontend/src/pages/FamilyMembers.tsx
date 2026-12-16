import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { UserPlus } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, PageHeader } from '@/components/ui/kit'
import { problemMessage } from '@/lib/importsApi'
import { createMember, getMembers } from '@/lib/portfolioApi'

const schema = z.object({
  display_name: z.string().trim().min(1, 'Name is required').max(120),
  relationship: z.string().max(40).optional(),
  pan: z.string().trim().toUpperCase().refine((v) => v === '' || /^[A-Z]{5}[0-9]{4}[A-Z]$/.test(v), 'PAN must look like ABCDE1234F').optional(),
})
type Form = z.infer<typeof schema>
const Err = ({ m }: { m?: string }) => (m ? <p className="mt-1 text-xs text-danger">{m}</p> : null)

export function FamilyMembers() {
  const qc = useQueryClient()
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const { register, handleSubmit, reset, formState: { errors } } = useForm<Form>({ resolver: zodResolver(schema) })
  const add = useMutation({ mutationFn: createMember, onSuccess: () => { reset(); qc.invalidateQueries({ queryKey: ['members'] }) } })
  return (
    <div className="max-w-3xl">
      <PageHeader title="Family Members" subtitle="Each person has one PAN. It is stored encrypted and shown masked. You can also map a PAN while importing a statement." />
      <Card className="mb-5 p-0">
        <div className="p-5 pb-3"><CardHeader title="Members" /></div>
        <table className="tbl">
          <thead><tr><th>Name</th><th>Relationship</th><th>PAN</th></tr></thead>
          <tbody>
            {members.data?.map((m) => <tr key={m.id}><td className="font-medium">{m.display_name}</td><td className="text-muted">{m.relationship ?? '—'}</td><td>{m.pan_masked ?? <Badge tone="warn">Not mapped</Badge>}</td></tr>)}
            {members.data?.length === 0 && <tr><td colSpan={3} className="py-6 text-center text-muted">No members yet. Add one below or import a statement.</td></tr>}
          </tbody>
        </table>
      </Card>
      <Card>
        <CardHeader title="Add a member" />
        <form className="grid gap-4 sm:grid-cols-3" onSubmit={handleSubmit((v) => add.mutate({ display_name: v.display_name, relationship: v.relationship || undefined, pan: v.pan || undefined }))}>
          <div><label className="mb-1 block text-xs font-semibold text-muted">Name</label><input className="field" placeholder="e.g. Asha" {...register('display_name')} /><Err m={errors.display_name?.message} /></div>
          <div><label className="mb-1 block text-xs font-semibold text-muted">Relationship (optional)</label><input className="field" placeholder="e.g. Spouse" {...register('relationship')} /></div>
          <div><label className="mb-1 block text-xs font-semibold text-muted">PAN (optional)</label><input className="field uppercase" placeholder="ABCDE1234F" autoComplete="off" {...register('pan')} /><Err m={errors.pan?.message} /></div>
          <div className="sm:col-span-3"><Button variant="primary" type="submit" icon={<UserPlus className="size-4" />} loading={add.isPending}>Add member</Button></div>
        </form>
        {add.isError && <Alert tone="error" className="mt-4">{problemMessage(add.error)}</Alert>}
      </Card>
    </div>
  )
}
