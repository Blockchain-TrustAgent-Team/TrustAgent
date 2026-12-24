<script setup lang="ts">
import type {Row} from '../api/client'
defineProps<{requirements?:string[],results?:Row[]}>()
const verdicts:Record<string,string>={PASS:'满足',FAIL:'不满足',UNKNOWN:'证据不足'}
</script>
<template>
<section class="acceptance-standard"><h3>交付要求与验收</h3>
<p>{{results?'AI 结合成果和程序核验结果提供以下参考意见；新规则下不参与投票，由买家验收。':'以下交付要求就是验收标准，确认报价时一并确认。'}}</p>
<ol v-if="results"><li v-for="(item,index) in results" :key="index"><b>{{item.requirement}}</b><p>{{verdicts[item.verdict]||'结果未返回'}} · {{item.explanation}}</p></li></ol>
<ol v-else><li v-for="(item,index) in requirements||[]" :key="index">{{item}}</li></ol>
</section>
</template>
