import {ref} from 'vue'
import {list,type Row} from './api/client'
import {organizationName as displayName} from './display'

const names=ref<Record<string,string>>({})
export async function loadOrganizations(){
 const rows=await list('/organizations')
 names.value=Object.fromEntries(rows.map(row=>[row.org_id,row.name]))
}
export function clearOrganizations(){names.value={}}
export function organizationName(row:Row){return displayName(row,names.value)}
