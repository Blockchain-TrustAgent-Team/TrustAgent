<script setup lang="ts">
import {ref,watch,onUnmounted} from 'vue'
import {api,segment,type Row} from '../api/client'
import {transactionStatus,transactionTitle,transactionExplanation} from '../display'
import CodeId from './CodeId.vue'
import Status from './Status.vue'

const props=defineProps<{id:string}>()
const transaction=ref<Row>(),busy=ref(false),error=ref('')
let generation=0
async function load(){
 const current=++generation
 busy.value=true
 error.value=''
 transaction.value=undefined
 try{
  const result=await api('/blockchain/transactions/'+segment(props.id))
  if(current===generation)transaction.value=result
 }catch(e){if(current===generation)error.value=(e as Error).message}
 finally{if(current===generation)busy.value=false}
}
watch(()=>props.id,load,{immediate:true})
onUnmounted(()=>{generation++})
</script>
<template>
<div class="row"><h3>{{transaction?transactionTitle(transaction):'交易核验'}}</h3>
<button class="lite" :disabled="busy" @click="load">刷新核验</button></div>
<p v-if="busy" role="status">正在查询链上记录…</p>
<p v-if="error" role="alert">{{error}}</p>
<template v-if="transaction">
<p><Status kind="tx" :value="transactionStatus(transaction)"/></p>
<p>{{transactionExplanation(transaction)}}</p>
<p v-if="transactionStatus(transaction)==='VALID'">这笔交易已通过链上验证。</p>
<p v-else-if="transactionStatus(transaction)==='INVALID'">这笔交易未通过链上验证，不能据此认定业务操作成功。</p>
<p v-else>确认结果尚未明确，请稍后刷新核验。</p>
<p v-if="transaction.block_number!==undefined&&transaction.block_number!==null">所在区块：第 {{transaction.block_number}} 块</p>
</template>
<details><summary>查看交易编号与原始字段</summary>
<CodeId :value="id" title="交易编号"/>
<pre v-if="transaction">{{JSON.stringify(transaction,null,2)}}</pre></details>
</template>
