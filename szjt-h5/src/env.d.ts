/** .vue 单文件组件模块声明（vue-tsc 在纯 .ts 文件 import .vue 时需要） */
declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<{}, {}, any>
  export default component
}
